/* SPI-only coordinator: PL master -> MCU slave -> PS DDR -> UART.
 * No TX/RX handshake pins. Hardware Flash isolation is required before use.
 */
#include "xparameters.h"
#include "xgpio.h"
#include "xuartps.h"
#include "xil_printf.h"
#include "xtime_l.h"
#include "sleep.h"
#include <stdint.h>
#include "radar_processing.h"
#define BYTES 47136u
static XGpio io,fft_operand;static XUartPs uart;
static uint32_t control;static uint16_t request_id;
static uint8_t data[BYTES] __attribute__((aligned(64)));
static uint32_t fft_toggle;
static uint16_t frame_seq;
static int have_frame, primed;
static unsigned frame_count;
static uint32_t power_map[RADAR_CELLS];
static uint16_t crcword(uint16_t c,uint16_t v){unsigned i;for(i=0;i<16;i++){unsigned b=((c>>15)^((v>>(15-i))&1))&1;c=(uint16_t)(c<<1);if(b)c^=0x1021;}return c;}
static int expired(XTime t,unsigned ms){XTime now;XTime_GetTime(&now);return now-t>(XTime)COUNTS_PER_SECOND*ms/1000;}
static int word(uint16_t tx,uint16_t *rx){XTime t;uint32_t s;
 control^=1;XGpio_DiscreteWrite(&io,1,((uint32_t)tx<<16)|control|(fft_toggle<<4));XTime_GetTime(&t);
 do{s=XGpio_DiscreteRead(&io,2);if(expired(t,20))return 0;}while((s&2)||((s&1)!=(control&1)));
 *rx=(uint16_t)(s>>16);usleep(100);return 1;
}
/* Response has 7 header words, up to 64 payload bytes, final CRC16. */
static int exchange(uint16_t op,uint32_t offset,uint16_t length,uint8_t *payload,uint16_t *flags){
 uint16_t q[8],h[7],w,c=0xffff,id=++request_id;unsigned i,n;
 q[0]=0xd5a0;q[1]=op;q[2]=id;q[3]=(uint16_t)offset;q[4]=(uint16_t)(offset>>16);q[5]=length;q[6]=0;
 for(i=0;i<7;i++){c=crcword(c,q[i]);}
 q[7]=c;
 for(i=0;i<8;i++)if(!word(q[i],&w))return 0;
 for(i=0;i<64;i++){if(!word(0xffff,&w))return 0;if(w==0x5ad0)break;}
 if(i==64){return 0;}
 h[0]=w;
 for(i=1;i<7;i++)if(!word(0xffff,&h[i]))return 0;
 if(h[1]!=op||h[2]!=id||h[4]!=length||h[5]!=(uint16_t)offset||h[6]!=(uint16_t)(offset>>16))return 0;
 c=0xffff;for(i=0;i<7;i++)c=crcword(c,h[i]);n=(length+1)/2;
 for(i=0;i<n;i++){if(!word(0xffff,&w))return 0;c=crcword(c,w);payload[2*i]=(uint8_t)(w>>8);if(2*i+1<length)payload[2*i+1]=(uint8_t)w;}
 if(!word(0xffff,&w)||w!=c)return 0;
 *flags=h[3];return !(h[3]&0x8000);
}
static int wait_ready(uint16_t *f){XTime t;XTime_GetTime(&t);
 do{if(!exchange(1,0,0,0,f))return 0;if(*f&4)return 0;if(expired(t,5000))return 0;usleep(1000);}while(*f&1);return 1;
}
static uint16_t load16(const uint8_t *p) {
    return (uint16_t)p[0] | ((uint16_t)p[1] << 8);
}
static int fft_command(unsigned op,unsigned address,uint32_t operand,uint32_t *value) {
    XTime start;
    uint32_t status, request;
    if(op==1)XGpio_DiscreteWrite(&fft_operand,1,operand);
    fft_toggle^=1u;
    request=(address<<16)|(op<<5)|(fft_toggle<<4)|8u|control;
    XGpio_DiscreteWrite(&io,1,request);
    XTime_GetTime(&start);
    do {
        status=XGpio_DiscreteRead(&io,2);
        if(expired(start,100))return 0;
    } while((status>>16)!=0x5244u || (status&2u) || (status&1u)!=fft_toggle);
    if(op==2 && !(status&4u))return 0;
    if(value){
        XGpio_DiscreteWrite(&io,1,request|256u);
        (void)XGpio_DiscreteRead(&io,2);
        *value=XGpio_DiscreteRead(&io,2);
    }
    return 1;
}
static unsigned bit_reverse(unsigned v,unsigned bits) {
    unsigned result=0;
    while(bits--){result=(result<<1)|(v&1u);v>>=1;}
    return result;
}
static int process_frame(void) {
    unsigned d,r;
    for(d=0;d<RADAR_DOPPLER;d++){
        for(r=0;r<RADAR_RANGE;r++){
            uint32_t sample=0;
            unsigned address=(bit_reverse(d,5)<<9)|bit_reverse(r,9);
            if(d<23){
                const uint8_t *p=data+32+4*(d*RADAR_RANGE+r);
                sample=radar_window_sample(load16(p),load16(p+2),d,r);
            }
            if(!fft_command(1,address,sample,0))return 0;
        }
    }
    if(!fft_command(2,0,0,0))return 0;
    for(d=0;d<RADAR_DOPPLER;d++)
        for(r=0;r<RADAR_RANGE;r++)
            if(!fft_command(3,d*RADAR_RANGE+r,0,&power_map[d*RADAR_RANGE+r]))return 0;
    return 1;
}
/* Trigger with offset zero. The legacy MCU owns beam selection and
 * publishes the previous capture when a subsequent trigger completes. */
static void capture(int prime)
{
    uint16_t flags = 0;
    uint16_t checksum = 0;
    uint16_t sequence;
    unsigned beam, offset, index, count;
    static RadarDetection points[256];

    if (!exchange(1, 0, 0, 0, &flags) || (flags & 5u)) {
        xil_printf("ERROR SPI status flags=%04x\r\n", flags);
        return;
    }
    if (prime && (primed || (flags & 2u))) {
        xil_printf("ERROR use c to retrieve the next frame\r\n");
        return;
    }
    if (!(flags & 2u)) {
        if (!prime && !primed) {
            xil_printf("ERROR prime with p first\r\n");
            return;
        }
        if (!exchange(2, 0, 0, 0, &flags) || !wait_ready(&flags)) {
            xil_printf("ERROR SPI trigger/status flags=%04x\r\n", flags);
            return;
        }
        primed = 1;
        if (prime) {
            xil_printf("PRIME COMPLETE flags=%04x\r\n", flags);
            return;
        }
        if (!(flags & 2u)) {
            xil_printf("ERROR no previous frame\r\n");
            return;
        }
    }
    have_frame = 0;
    for (offset = 0; offset < BYTES; offset += 64u) {
        unsigned length = BYTES - offset;
        if (length > 64u) length = 64u;
        if (!exchange(3, offset, (uint16_t)length, data + offset, &flags)) {
            xil_printf("ERROR SPI read offset=%u\r\n", offset);
            return;
        }
    }
    for (index = 0; index < 32u; index += 2u) checksum ^= load16(data + index);
    beam = load16(data + 6);
    sequence = load16(data + 28);
    if (checksum || load16(data) != 0xa610u || load16(data + 2) != 3u ||
        load16(data + 4) != 16u || beam >= 19u ||
        load16(data + 8) != (uint16_t)((int)beam * 500 - 4500) ||
        load16(data + 12) != 512u || load16(data + 14) != 23u ||
        load16(data + 16) != 24u || load16(data + 18) != 4u ||
        load16(data + 24) != BYTES || load16(data + 26) != 32u) {
        xil_printf("ERROR invalid radar frame header seq=%u\r\n", sequence);
        return;
    }
    if (!process_frame()) {
        xil_printf("ERROR PL FFT timeout\r\n");
        return;
    }
    count = radar_cfar(power_map, points, 256u);
    if (!exchange(4, sequence, 0, 0, &flags)) {
        xil_printf("ERROR SPI ACK seq=%u\r\n", sequence);
        return;
    }
    frame_seq = sequence;
    have_frame = 1;
    primed = 1;
    xil_printf("FFT COMPLETE seq=%u range_bins=512 doppler_bins=32 CRC16_PER_CHUNK=PASS\r\n",
               sequence);
    xil_printf("BEGIN DET pose=%u seq=%u beam=%u hits=%u exported=%u\r\n",
               frame_count++, sequence, beam, count, count > 256u ? 256u : count);
    for (index = 0; index < count && index < 256u; ++index) {
        const RadarDetection *point = &points[index];
        int doppler = point->doppler < 16u ? (int)point->doppler : (int)point->doppler - 32;
        xil_printf("DET %u %d %u %u\r\n", point->range, doppler, point->power, point->noise);
    }
    xil_printf("END DET\r\n");
}
static void dump(int heatmap) {
    unsigned i,words=heatmap?RADAR_CELLS:BYTES;
    if(!have_frame){xil_printf("ERROR no completed frame\r\n");return;}
    xil_printf("BEGIN %s seq=%u count=%u\r\n",heatmap?"POWER":"RAW",frame_seq,words);
    for(i=0;i<words;i++){
        if(heatmap)xil_printf("%08x",power_map[i]);else xil_printf("%02x",data[i]);
        xil_printf((i%16==15)?"\r\n":" ");
    }
    xil_printf("END %s\r\n",heatmap?"POWER":"RAW");
}
int main(void){
    XUartPs_Config *u=XUartPs_LookupConfig(XPAR_XUARTPS_0_DEVICE_ID);
    uint8_t ch;
    char line[64];
    unsigned used=0;
    int oversized=0;
    uint16_t f=0;
    if(!u||XUartPs_CfgInitialize(&uart,u,u->BaseAddress)!=XST_SUCCESS)return 1;
    XUartPs_SetBaudRate(&uart,115200);
    XUartPs_SetOperMode(&uart,XUARTPS_OPER_MODE_NORMAL);
    if(XGpio_Initialize(&io,XPAR_AXI_GPIO_0_DEVICE_ID)!=XST_SUCCESS ||
       XGpio_Initialize(&fft_operand,XPAR_AXI_GPIO_CONFIG_DEVICE_ID)!=XST_SUCCESS)return 2;
    XGpio_SetDataDirection(&io,1,0);
    XGpio_SetDataDirection(&io,2,~0u);
    XGpio_SetDataDirection(&fft_operand,1,0);
    XGpio_DiscreteWrite(&io,1,4);
    usleep(1000);
    XGpio_DiscreteWrite(&io,1,0);
    xil_printf("Z100 QSPI 2D FFT / PS CFAR / MCU v0.7.0\r\n");
    while(1)if(XUartPs_Recv(&uart,&ch,1)){
        if(ch=='\r'||ch=='\n'){
            line[used]=0;
            if(oversized)xil_printf("ERROR command too long\r\n");
            else if(used==1 && line[0]=='p')capture(1);
            else if(used==1 && line[0]=='c')capture(0);
            else if(used==1 && line[0]=='s'){
                if(exchange(1,0,0,0,&f))xil_printf("SPI STATUS flags=%04x\r\n",f);
                else xil_printf("ERROR SPI status\r\n");
            }else if(used==1 && line[0]=='r')dump(0);
            else if(used==1 && line[0]=='h')dump(1);
            else if(used)xil_printf("ERROR use s, p, c, r, h\r\n");
            used=0;oversized=0;
        }else if(used<sizeof(line)-1)line[used++]=(char)ch;
        else oversized=1;
    }
}
