module sync_fifo (
    input  wire       clk,
    input  wire       rst_n,
    input  wire       push,
    input  wire       pop,
    input  wire [7:0] din,
    output wire [7:0] dout,
    output wire       full,
    output wire       empty
);
    reg [7:0] mem [0:3];
    reg [2:0] wr_ptr, rd_ptr;
    wire [2:0] count = wr_ptr - rd_ptr;

    assign empty = (count == 3'd0);
    assign full  = (count == 3'd4);
    assign dout  = mem[rd_ptr[1:0]];

    always @(posedge clk or negedge rst_n) begin
        if (!rst_n) begin
            wr_ptr <= 3'd0;
            rd_ptr <= 3'd0;
        end else begin
            if (push && !full)  wr_ptr <= wr_ptr + 3'd1;
            if (pop  && !empty) rd_ptr <= rd_ptr + 3'd1;
        end
    end

    always @(posedge clk)
        if (push && !full) mem[wr_ptr[1:0]] <= din;

`ifdef FORMAL
    always @* begin
        assert (count <= 3'd4);
        assert (!(full && empty));
    end
`endif
endmodule
