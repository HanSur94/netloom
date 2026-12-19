`timescale 1ns/1ps
module tb;
  reg clk = 0, rst = 1; wire [7:0] count;
  counter dut(.clk(clk), .rst(rst), .count(count));
  initial begin
    #10 rst = 0;
    repeat (5) #10 clk = ~clk;
    if (count == 2) $display("IVERILOG_SIM_PASS count=%0d", count);
    else $display("IVERILOG_SIM_FAIL count=%0d", count);
    $finish;
  end
endmodule
