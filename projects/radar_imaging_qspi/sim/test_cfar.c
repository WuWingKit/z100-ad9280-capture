#include <assert.h>
#include <stdio.h>
#include "radar_processing.h"
int main(void) {
    static uint32_t map[RADAR_CELLS];
    RadarDetection detections[8];
    unsigned i,count;
    (void)radar_window_sample(123,456,0,0);
    for(i=0;i<RADAR_CELLS;i++)map[i]=100;
    map[37]=2000;
    map[31*512+37]=1999;
    map[27*512+91]=2400;
    map[100]=900;
    map[2]=5000; /* Border ignored. */
    count=radar_cfar(map,detections,8);
    assert(count==2);
    assert(detections[0].range==37 && detections[0].doppler==0 && detections[0].noise==100);
    assert(detections[1].range==91 && detections[1].doppler==27 && detections[1].noise==100);
    assert(radar_cfar(map,detections,1)==2);
    puts("CFAR_PASS wrap, zero-Doppler, threshold, range border, bounded output");
    return 0;
}
