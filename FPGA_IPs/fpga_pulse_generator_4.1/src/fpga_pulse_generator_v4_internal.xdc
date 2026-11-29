# Internal v4.1 timing intent. This file is packaged with the IP and is used
# for implementation only. The enclosing Vivado project must define the
# s00_axi_aclk clock and all board-level I/O constraints.

# fetch_addr_q is deliberately held unchanged for three complete clocks before
# the asynchronous LUTRAM value is committed to the three-section register
# buffer. Only the final registered value is consumed by the CU.
set fetch_addr_regs [get_cells -quiet -hier -filter {NAME =~ *inst_fpga_pulse_gen_mem/fetch_addr_q_reg* && IS_SEQUENTIAL}]
set section_buffer_regs [get_cells -quiet -hier -filter {NAME =~ *inst_fpga_pulse_gen_mem/section_buffer_reg* && IS_SEQUENTIAL}]

set_multicycle_path 3 -setup -from $fetch_addr_regs -to $section_buffer_regs
set_multicycle_path 2 -hold  -from $fetch_addr_regs -to $section_buffer_regs
