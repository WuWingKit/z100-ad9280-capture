`timescale 1ns/1ps
// Compatibility shell: existing AXI GPIO controls a Mode0 16-bit SPI master.
// FIFO/DMA is idle in this diagnostic route; PS stores SPI responses in DDR.
module radar_frame_capture #(
 parameter integer SAMPLE_POINTS=512,CAPTURE_CHIRPS=24,PAYLOAD_CHIRPS=23,
 parameter integer SYNC_PULSE_CYCLES=1000,DEFAULT_PRIME_CYCLES=5000000,
 parameter integer DEFAULT_TIMEOUT_CYCLES=20000000,HALF_DIV=500
)(input wire axis_clk,rst_n,input wire [31:0] command,prime_wait_cycles,timeout_cycles,
 output reg spi_sclk,spi_cs_n,spi_mosi,input wire mcu_ready,output wire radar_sync,
 input wire fifo_full,stream_done,output wire [31:0] fifo_din,
 output wire fifo_wr_en,fifo_reset,axis_reset_n,output wire [15:0] frame_bytes_axis,
 output wire [31:0] status);
 wire reset_n=rst_n&&!command[2];
 (* ASYNC_REG="TRUE" *)reg [1:0] miso_pipe;
 reg seen,done,busy;reg [15:0] tx,rx;reg [5:0] edge_count;reg [15:0] divider;
 wire [31:0] fft_status;
 radar_fft2d fft(axis_clk, reset_n, command, prime_wait_cycles, fft_status);
 assign status=command[3]?fft_status:{rx,14'd0,busy,done};
 assign fifo_din=0;assign fifo_wr_en=0;assign fifo_reset=!reset_n;
 assign axis_reset_n=reset_n;assign frame_bytes_axis=47136;assign radar_sync=0;
 always @(posedge axis_clk)begin
  miso_pipe<={miso_pipe[0],mcu_ready};
  if(!reset_n)begin seen<=0;done<=0;busy<=0;spi_sclk<=0;spi_cs_n<=1;
   spi_mosi<=0;tx<=0;rx<=0;divider<=0;edge_count<=0;end
  else if(!busy)begin
   if(!command[3] && command[0]!=seen)begin
    seen<=command[0];tx<=command[31:16];rx<=0;spi_mosi<=command[31];
    spi_cs_n<=0;spi_sclk<=0;busy<=1;divider<=HALF_DIV-1;edge_count<=0;
   end
  end else if(divider!=0)divider<=divider-1;
  else begin
   divider<=HALF_DIV-1;edge_count<=edge_count+1;
   if(!spi_sclk)begin spi_sclk<=1;rx<={rx[14:0],miso_pipe[1]};end
   else begin
    spi_sclk<=0;tx<={tx[14:0],1'b0};spi_mosi<=tx[14];
    if(edge_count==31)begin busy<=0;done<=seen;spi_cs_n<=1;end
   end
  end
 end
endmodule

// In-place radix-2 DIT, one complex butterfly at a time and a single BRAM array.
// GPIO command: bit3 mode, bit4 toggle, [7:5] op (1=write, 2=start, 3=read),
// bit8 result select, [29:16] address. Operand is config GPIO channel 1.
module radar_fft2d(input wire clk,reset_n,input wire [31:0] cmd,operand,
                   output wire [31:0] status);
 localparam IDLE=0, READ_A=1, READ_B=2, CALC=3, WRITE_A=4, WRITE_B=5,
            POWER_READ=6, POWER_CALC=7, WRITE_INPUT=8;
 reg [3:0] state;
 reg seen,ack,ready;
 reg slow;
 reg [3:0] stage;
 reg [8:0] butterfly,vector;
 reg [13:0] address_a,address_b,host_address;
 reg [31:0] result_a,result_b,input_data,output_power;
 (* ram_style="block" *) reg [31:0] samples [0:16383];
 reg [31:0] read_data,value_a;
 reg [13:0] address;
 reg [31:0] write_data;
 reg write_enable;
 wire [8:0] half_span=9'd1<<stage;
 wire [8:0] index_a=((butterfly>>stage)<<(stage+1))|(butterfly&(half_span-1'b1));
 wire [8:0] index_b=index_a|half_span;
 wire [7:0] phase=(butterfly&(half_span-1'b1))<<(8-stage);
 function [31:0] twiddle;
 input [7:0] n;
 begin
 case(n)
 0:twiddle=32'h00007fff;
 1:twiddle=32'hfe6e7ffd;
 2:twiddle=32'hfcdc7ff5;
 3:twiddle=32'hfb4a7fe9;
 4:twiddle=32'hf9b87fd8;
 5:twiddle=32'hf8277fc1;
 6:twiddle=32'hf6967fa6;
 7:twiddle=32'hf5057f86;
 8:twiddle=32'hf3747f61;
 9:twiddle=32'hf1e47f37;
 10:twiddle=32'hf0557f09;
 11:twiddle=32'heec67ed5;
 12:twiddle=32'hed387e9c;
 13:twiddle=32'hebab7e5f;
 14:twiddle=32'hea1e7e1d;
 15:twiddle=32'he8927dd5;
 16:twiddle=32'he7077d89;
 17:twiddle=32'he57e7d39;
 18:twiddle=32'he3f57ce3;
 19:twiddle=32'he26d7c88;
 20:twiddle=32'he0e67c29;
 21:twiddle=32'hdf617bc5;
 22:twiddle=32'hdddd7b5c;
 23:twiddle=32'hdc5a7aee;
 24:twiddle=32'hdad87a7c;
 25:twiddle=32'hd9587a05;
 26:twiddle=32'hd7da7989;
 27:twiddle=32'hd65d7909;
 28:twiddle=32'hd4e17884;
 29:twiddle=32'hd36777fa;
 30:twiddle=32'hd1ef776b;
 31:twiddle=32'hd07976d8;
 32:twiddle=32'hcf057641;
 33:twiddle=32'hcd9275a5;
 34:twiddle=32'hcc217504;
 35:twiddle=32'hcab3745f;
 36:twiddle=32'hc94673b5;
 37:twiddle=32'hc7dc7307;
 38:twiddle=32'hc6747254;
 39:twiddle=32'hc50e719d;
 40:twiddle=32'hc3aa70e2;
 41:twiddle=32'hc2487022;
 42:twiddle=32'hc0e96f5e;
 43:twiddle=32'hbf8d6e96;
 44:twiddle=32'hbe326dc9;
 45:twiddle=32'hbcdb6cf8;
 46:twiddle=32'hbb866c23;
 47:twiddle=32'hba336b4a;
 48:twiddle=32'hb8e46a6d;
 49:twiddle=32'hb797698b;
 50:twiddle=32'hb64c68a6;
 51:twiddle=32'hb50567bc;
 52:twiddle=32'hb3c166cf;
 53:twiddle=32'hb27f65dd;
 54:twiddle=32'hb14164e8;
 55:twiddle=32'hb00563ee;
 56:twiddle=32'haecd62f1;
 57:twiddle=32'had9861f0;
 58:twiddle=32'hac6560eb;
 59:twiddle=32'hab375fe3;
 60:twiddle=32'haa0b5ed7;
 61:twiddle=32'ha8e35dc7;
 62:twiddle=32'ha7be5cb3;
 63:twiddle=32'ha69c5b9c;
 64:twiddle=32'ha57e5a82;
 65:twiddle=32'ha4645964;
 66:twiddle=32'ha34d5842;
 67:twiddle=32'ha239571d;
 68:twiddle=32'ha12955f5;
 69:twiddle=32'ha01d54c9;
 70:twiddle=32'h9f15539b;
 71:twiddle=32'h9e105268;
 72:twiddle=32'h9d0f5133;
 73:twiddle=32'h9c124ffb;
 74:twiddle=32'h9b184ebf;
 75:twiddle=32'h9a234d81;
 76:twiddle=32'h99314c3f;
 77:twiddle=32'h98444afb;
 78:twiddle=32'h975a49b4;
 79:twiddle=32'h96754869;
 80:twiddle=32'h9593471c;
 81:twiddle=32'h94b645cd;
 82:twiddle=32'h93dd447a;
 83:twiddle=32'h93084325;
 84:twiddle=32'h923741ce;
 85:twiddle=32'h916a4073;
 86:twiddle=32'h90a23f17;
 87:twiddle=32'h8fde3db8;
 88:twiddle=32'h8f1e3c56;
 89:twiddle=32'h8e633af2;
 90:twiddle=32'h8dac398c;
 91:twiddle=32'h8cf93824;
 92:twiddle=32'h8c4b36ba;
 93:twiddle=32'h8ba1354d;
 94:twiddle=32'h8afc33df;
 95:twiddle=32'h8a5b326e;
 96:twiddle=32'h89bf30fb;
 97:twiddle=32'h89282f87;
 98:twiddle=32'h88952e11;
 99:twiddle=32'h88062c99;
 100:twiddle=32'h877c2b1f;
 101:twiddle=32'h86f729a3;
 102:twiddle=32'h86772826;
 103:twiddle=32'h85fb26a8;
 104:twiddle=32'h85842528;
 105:twiddle=32'h851223a6;
 106:twiddle=32'h84a42223;
 107:twiddle=32'h843b209f;
 108:twiddle=32'h83d71f1a;
 109:twiddle=32'h83781d93;
 110:twiddle=32'h831d1c0b;
 111:twiddle=32'h82c71a82;
 112:twiddle=32'h827718f9;
 113:twiddle=32'h822b176e;
 114:twiddle=32'h81e315e2;
 115:twiddle=32'h81a11455;
 116:twiddle=32'h816412c8;
 117:twiddle=32'h812b113a;
 118:twiddle=32'h80f70fab;
 119:twiddle=32'h80c90e1c;
 120:twiddle=32'h809f0c8c;
 121:twiddle=32'h807a0afb;
 122:twiddle=32'h805a096a;
 123:twiddle=32'h803f07d9;
 124:twiddle=32'h80280648;
 125:twiddle=32'h801704b6;
 126:twiddle=32'h800b0324;
 127:twiddle=32'h80030192;
 128:twiddle=32'h80010000;
 129:twiddle=32'h8003fe6e;
 130:twiddle=32'h800bfcdc;
 131:twiddle=32'h8017fb4a;
 132:twiddle=32'h8028f9b8;
 133:twiddle=32'h803ff827;
 134:twiddle=32'h805af696;
 135:twiddle=32'h807af505;
 136:twiddle=32'h809ff374;
 137:twiddle=32'h80c9f1e4;
 138:twiddle=32'h80f7f055;
 139:twiddle=32'h812beec6;
 140:twiddle=32'h8164ed38;
 141:twiddle=32'h81a1ebab;
 142:twiddle=32'h81e3ea1e;
 143:twiddle=32'h822be892;
 144:twiddle=32'h8277e707;
 145:twiddle=32'h82c7e57e;
 146:twiddle=32'h831de3f5;
 147:twiddle=32'h8378e26d;
 148:twiddle=32'h83d7e0e6;
 149:twiddle=32'h843bdf61;
 150:twiddle=32'h84a4dddd;
 151:twiddle=32'h8512dc5a;
 152:twiddle=32'h8584dad8;
 153:twiddle=32'h85fbd958;
 154:twiddle=32'h8677d7da;
 155:twiddle=32'h86f7d65d;
 156:twiddle=32'h877cd4e1;
 157:twiddle=32'h8806d367;
 158:twiddle=32'h8895d1ef;
 159:twiddle=32'h8928d079;
 160:twiddle=32'h89bfcf05;
 161:twiddle=32'h8a5bcd92;
 162:twiddle=32'h8afccc21;
 163:twiddle=32'h8ba1cab3;
 164:twiddle=32'h8c4bc946;
 165:twiddle=32'h8cf9c7dc;
 166:twiddle=32'h8dacc674;
 167:twiddle=32'h8e63c50e;
 168:twiddle=32'h8f1ec3aa;
 169:twiddle=32'h8fdec248;
 170:twiddle=32'h90a2c0e9;
 171:twiddle=32'h916abf8d;
 172:twiddle=32'h9237be32;
 173:twiddle=32'h9308bcdb;
 174:twiddle=32'h93ddbb86;
 175:twiddle=32'h94b6ba33;
 176:twiddle=32'h9593b8e4;
 177:twiddle=32'h9675b797;
 178:twiddle=32'h975ab64c;
 179:twiddle=32'h9844b505;
 180:twiddle=32'h9931b3c1;
 181:twiddle=32'h9a23b27f;
 182:twiddle=32'h9b18b141;
 183:twiddle=32'h9c12b005;
 184:twiddle=32'h9d0faecd;
 185:twiddle=32'h9e10ad98;
 186:twiddle=32'h9f15ac65;
 187:twiddle=32'ha01dab37;
 188:twiddle=32'ha129aa0b;
 189:twiddle=32'ha239a8e3;
 190:twiddle=32'ha34da7be;
 191:twiddle=32'ha464a69c;
 192:twiddle=32'ha57ea57e;
 193:twiddle=32'ha69ca464;
 194:twiddle=32'ha7bea34d;
 195:twiddle=32'ha8e3a239;
 196:twiddle=32'haa0ba129;
 197:twiddle=32'hab37a01d;
 198:twiddle=32'hac659f15;
 199:twiddle=32'had989e10;
 200:twiddle=32'haecd9d0f;
 201:twiddle=32'hb0059c12;
 202:twiddle=32'hb1419b18;
 203:twiddle=32'hb27f9a23;
 204:twiddle=32'hb3c19931;
 205:twiddle=32'hb5059844;
 206:twiddle=32'hb64c975a;
 207:twiddle=32'hb7979675;
 208:twiddle=32'hb8e49593;
 209:twiddle=32'hba3394b6;
 210:twiddle=32'hbb8693dd;
 211:twiddle=32'hbcdb9308;
 212:twiddle=32'hbe329237;
 213:twiddle=32'hbf8d916a;
 214:twiddle=32'hc0e990a2;
 215:twiddle=32'hc2488fde;
 216:twiddle=32'hc3aa8f1e;
 217:twiddle=32'hc50e8e63;
 218:twiddle=32'hc6748dac;
 219:twiddle=32'hc7dc8cf9;
 220:twiddle=32'hc9468c4b;
 221:twiddle=32'hcab38ba1;
 222:twiddle=32'hcc218afc;
 223:twiddle=32'hcd928a5b;
 224:twiddle=32'hcf0589bf;
 225:twiddle=32'hd0798928;
 226:twiddle=32'hd1ef8895;
 227:twiddle=32'hd3678806;
 228:twiddle=32'hd4e1877c;
 229:twiddle=32'hd65d86f7;
 230:twiddle=32'hd7da8677;
 231:twiddle=32'hd95885fb;
 232:twiddle=32'hdad88584;
 233:twiddle=32'hdc5a8512;
 234:twiddle=32'hdddd84a4;
 235:twiddle=32'hdf61843b;
 236:twiddle=32'he0e683d7;
 237:twiddle=32'he26d8378;
 238:twiddle=32'he3f5831d;
 239:twiddle=32'he57e82c7;
 240:twiddle=32'he7078277;
 241:twiddle=32'he892822b;
 242:twiddle=32'hea1e81e3;
 243:twiddle=32'hebab81a1;
 244:twiddle=32'hed388164;
 245:twiddle=32'heec6812b;
 246:twiddle=32'hf05580f7;
 247:twiddle=32'hf1e480c9;
 248:twiddle=32'hf374809f;
 249:twiddle=32'hf505807a;
 250:twiddle=32'hf696805a;
 251:twiddle=32'hf827803f;
 252:twiddle=32'hf9b88028;
 253:twiddle=32'hfb4a8017;
 254:twiddle=32'hfcdc800b;
 255:twiddle=32'hfe6e8003;
 default:twiddle=0;
 endcase
 end
 endfunction
 wire [31:0] tw=twiddle(phase);
 wire signed [15:0] ar=value_a[15:0], ai=value_a[31:16];
 wire signed [15:0] br=read_data[15:0], bi=read_data[31:16];
 wire signed [15:0] wr=tw[15:0], wi=tw[31:16];
 wire signed [31:0] rr=br*wr, ii=bi*wi, ri=br*wi, ir=bi*wr;
 wire signed [32:0] tr_full=$signed(rr)-$signed(ii), ti_full=$signed(ri)+$signed(ir);
 wire signed [17:0] tr=tr_full>>>15, ti=ti_full>>>15;
 wire signed [17:0] sum_r=($signed(ar)+tr)>>>1, sum_i=($signed(ai)+ti)>>>1;
 wire signed [17:0] dif_r=($signed(ar)-tr)>>>1, dif_i=($signed(ai)-ti)>>>1;
 wire signed [31:0] pow_r=br*br, pow_i=bi*bi;
 function [15:0] sat;
 input signed [17:0] v;
 begin
  if(v>32767) sat=16'h7fff;
  else if(v< -32768) sat=16'h8000;
  else sat=v[15:0];
 end
 endfunction
 assign status=cmd[8]?output_power:{16'h5244,13'd0,ready,(state!=IDLE),ack};
 always @* begin
  address=0;write_enable=0;write_data=0;
  case(state)
   READ_A:address=slow?{index_a[4:0],vector}:{vector[4:0],index_a};
   READ_B:address=slow?{index_b[4:0],vector}:{vector[4:0],index_b};
   WRITE_A:begin address=address_a;write_enable=1;write_data=result_a;end
   WRITE_B:begin address=address_b;write_enable=1;write_data=result_b;end
   POWER_READ:address=host_address;
   WRITE_INPUT:begin address=host_address;write_enable=1;write_data=input_data;end
   default:begin end
  endcase
 end
 always @(posedge clk) begin
  if(write_enable&&reset_n) samples[address]<=write_data;
  else read_data<=samples[address];
 end
 always @(posedge clk) begin
  if(!reset_n) begin
   state<=IDLE;seen<=0;ack<=0;ready<=0;slow<=0;stage<=0;
   butterfly<=0;vector<=0;host_address<=0;output_power<=0;
   address_a<=0;address_b<=0;value_a<=0;result_a<=0;result_b<=0;input_data<=0;
  end else case(state)
   IDLE:if(cmd[3]&&seen!=cmd[4])begin
    seen<=cmd[4];host_address<=cmd[29:16];input_data<=operand;
    case(cmd[7:5])
     1:begin ready<=0;state<=WRITE_INPUT;end
     2:begin ready<=0;slow<=0;stage<=0;butterfly<=0;vector<=0;state<=READ_A;end
     3:state<=POWER_READ;
     default:ack<=cmd[4];
    endcase
   end
   WRITE_INPUT:begin ack<=seen;state<=IDLE;end
   READ_A:begin address_a<=address;state<=READ_B;end
   READ_B:begin address_b<=address;value_a<=read_data;state<=CALC;end
   CALC:begin result_a<={sat(sum_i),sat(sum_r)};result_b<={sat(dif_i),sat(dif_r)};state<=WRITE_A;end
   WRITE_A:state<=WRITE_B;
   WRITE_B:begin
    state<=READ_A;
    if(butterfly==(slow?15:255))begin
     butterfly<=0;
     if(stage==(slow?4:8))begin
      stage<=0;
      if(vector==(slow?511:31))begin
       vector<=0;
       if(slow)begin ready<=1;ack<=seen;state<=IDLE;end
       else slow<=1;
      end else vector<=vector+1'b1;
     end else stage<=stage+1'b1;
    end else butterfly<=butterfly+1'b1;
   end
   POWER_READ:state<=POWER_CALC;
   POWER_CALC:begin output_power<=$unsigned(pow_r)+$unsigned(pow_i);ack<=seen;state<=IDLE;end
   default:state<=IDLE;
  endcase
 end
endmodule
