# sync_fifo design specification
- Single-clock synchronous FIFO, depth 4, width 8; rst_n is an active-low asynchronous reset.
- push writes din when not full; pop advances the read pointer when not empty; dout is the combinational head entry.
- push when full and pop when empty are ignored.
- Performance target: 100 MHz.
