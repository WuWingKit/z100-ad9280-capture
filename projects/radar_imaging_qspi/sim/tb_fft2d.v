`timescale 1ns/1ps
module tb_fft2d;
reg clk=0;
always #5 clk=~clk;
reg reset_n=0;
reg [31:0] cmd=0,operand=0;
wire [31:0] status;
reg toggle=0;
reg [31:0] input_data[0:180223], expected[0:180223];
integer j,k;
radar_fft2d dut(clk,reset_n,cmd,operand,status);
task request;
 input [2:0] op;
 input [13:0] address;
 input [31:0] value;
 begin
  @(negedge clk);
  toggle=~toggle;
  operand=value;
  cmd={2'b0,address,8'd0,op,toggle,1'b1,3'b0};
  @(negedge clk);
  while(status[0]!==toggle || status[1]!==0)@(negedge clk);
 end
endtask
initial begin
 $readmemh("fft_input.hex",input_data);
 $readmemh("fft_expected.hex",expected);
 repeat(4)@(negedge clk);
 reset_n=1;
 for(j=0;j<11;j=j+1)begin
  for(k=0;k<16384;k=k+1)request(1,k,input_data[j*16384+k]);
  request(2,0,0);
  if(status[2]!==1)$fatal(1,"FFT ready missing");
  for(k=0;k<16384;k=k+1)begin
   request(3,k,0);
   cmd[8]=1;
   @(negedge clk);
   if(status!==expected[j*16384+k])
    $fatal(1,"frame=%d cell=%d got=%h exp=%h",j,k,status,expected[j*16384+k]);
  end
  $display("FFT_REFERENCE_PASS frame=%d cells=16384",j);
 end
 $finish;
end
initial begin #100000000; $fatal(1,"test timed out");end
endmodule
