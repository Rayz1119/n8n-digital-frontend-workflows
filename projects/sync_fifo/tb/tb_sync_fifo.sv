`timescale 1ns/1ps
module tb_sync_fifo;
    reg clk = 0, rst_n = 0, push = 0, pop = 0;
    reg [7:0] din = 0;
    wire [7:0] dout;
    wire full, empty;
    sync_fifo dut (.clk(clk), .rst_n(rst_n), .push(push), .pop(pop),
                   .din(din), .dout(dout), .full(full), .empty(empty));
    always #5 clk = ~clk;

    reg [7:0] model [0:3];       // reference model
    integer head = 0, n = 0, i, seed, errors = 0;
    reg do_push, do_pop;

    initial begin
        if (!$value$plusargs("seed=%d", seed)) seed = 1;
        i = $urandom(seed);
        repeat (3) @(negedge clk);
        rst_n = 1;
        for (i = 0; i < 600; i = i + 1) begin
            @(negedge clk);
            if (empty !== (n == 0) || full !== (n == 4)) errors = errors + 1;
            if (n > 0 && dout !== model[head]) errors = errors + 1;
            // alternate phases biased toward writes/reads to guarantee full and empty are reached
            push = ($urandom % 4) < (((i / 50) % 2 == 0) ? 3 : 1);
            pop  = ($urandom % 4) < (((i / 50) % 2 == 0) ? 1 : 3);
            din  = $urandom;
            do_push = push && (n < 4);
            do_pop  = pop && (n > 0);
            if (do_push) model[(head + n) % 4] = din;
            if (do_pop) head = (head + 1) % 4;
            n = n + (do_push ? 1 : 0) - (do_pop ? 1 : 0);
        end
        if (errors == 0) $display("TEST PASSED (seed=%0d)", seed);
        else $display("TEST FAILED: %0d errors", errors);
        $finish;
    end
endmodule
