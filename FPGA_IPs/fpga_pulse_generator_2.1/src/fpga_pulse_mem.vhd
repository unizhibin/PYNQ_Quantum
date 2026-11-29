----------------------------------------------------------------------------------
-- Company: universty of stuttgart (IIS)
-- Engineer: Zhibin Zhao
-- 
-- Create Date: 18.06.2022 08:59:20
-- Design Name: 
-- Module Name: fpga_pulse_mem - Behavioral
-- Project Name: 
-- Target Devices: 
-- Tool Versions: 
-- Description: 
-- 
-- Dependencies: 
-- 
-- Revision:
-- Revision 0.01 - File Created
-- Additional Comments:
-- version 2.0 add gradient control
-- v2.1.2 (Claude, 2026/11/29): memory rewritten as one wide word per section
--   (C_NR_ACTIVITY x 32 bit, one write port, one read port) so it maps to LUTRAM/BRAM
--   instead of ~8k FF + 18 x 256:1 multiplexers. Entity and timing (1 cycle read latency,
--   read-before-write) are unchanged.
----------------------------------------------------------------------------------

-- ! Use standard library ieee
library IEEE;

-- ! Use logic elements
USE ieee.std_logic_1164.ALL;
-- ! Use numeric functions
USE ieee.numeric_std.ALL;
USE ieee.math_real.ALL;

-- ! Use library fpga_pulse_gen_pkg
USE work.fpga_pulse_gen_pkg.ALL;

entity fpga_pulse_mem is
    PORT (
        clk        						: IN  std_logic;
        i_wr_en    						: IN  std_logic;
		iv_write_sel_section			: IN  unsigned (C_DATA_WIDTH - 1 DOWNTO 0);
		
		iv_set_section_type				: IN  	unsigned (C_DATA_WIDTH - 1 DOWNTO 0);
		iv_set_delay					: IN  	unsigned (C_DATA_WIDTH - 1 DOWNTO 0);		
		iv_set_mux						: IN  	unsigned (C_DATA_WIDTH - 1 DOWNTO 0);
		iv_set_phase_ch0				: IN  	unsigned (C_DATA_WIDTH - 1 DOWNTO 0);
		iv_set_frequency_ch0			: IN  	unsigned (C_DATA_WIDTH - 1 DOWNTO 0);
		iv_set_phase_ch1				: IN  	unsigned (C_DATA_WIDTH - 1 DOWNTO 0);
		iv_set_frequency_ch1			: IN  	unsigned (C_DATA_WIDTH - 1 DOWNTO 0);
		iv_set_resetn_dds				: IN  	unsigned (C_DATA_WIDTH - 1 DOWNTO 0);
		iv_set_gradient_x				: IN 	unsigned(C_DATA_WIDTH - 1 DOWNTO 0);
		iv_set_gradient_y				: IN 	unsigned(C_DATA_WIDTH - 1 DOWNTO 0);
		iv_set_gradient_z				: IN 	unsigned(C_DATA_WIDTH - 1 DOWNTO 0);
		iv_set_gradient_x_ref			: IN 	unsigned(C_DATA_WIDTH - 1 DOWNTO 0);
		iv_set_gradient_y_ref			: IN 	unsigned(C_DATA_WIDTH - 1 DOWNTO 0);
		iv_set_gradient_z_ref			: IN 	unsigned(C_DATA_WIDTH - 1 DOWNTO 0);
		iv_set_gradient_x_sweep_offset	: IN	unsigned(C_DATA_WIDTH - 1 DOWNTO 0);
		iv_set_gradient_y_sweep_offset	: IN 	unsigned(C_DATA_WIDTH - 1 DOWNTO 0);
		iv_set_gradient_z_sweep_offset	: IN 	unsigned(C_DATA_WIDTH - 1 DOWNTO 0);
		iv_set_gradient_sweep			: IN 	unsigned(C_DATA_WIDTH - 1 DOWNTO 0);		

		iv_read_sel_section				: IN   unsigned (C_DATA_WIDTH - 1 DOWNTO 0);
		
		ov_section_type					: OUT  	unsigned (C_DATA_WIDTH - 1 DOWNTO 0);
		ov_set_delay					: OUT  	unsigned (C_DATA_WIDTH - 1 DOWNTO 0);	
		ov_set_mux						: OUT  	unsigned (C_DATA_WIDTH - 1 DOWNTO 0);
		ov_set_phase_ch0				: OUT  	unsigned (C_DATA_WIDTH - 1 DOWNTO 0);
		ov_set_frequency_ch0			: OUT  	unsigned (C_DATA_WIDTH - 1 DOWNTO 0);
		ov_set_phase_ch1				: OUT  	unsigned (C_DATA_WIDTH - 1 DOWNTO 0);
		ov_set_frequency_ch1			: OUT  	unsigned (C_DATA_WIDTH - 1 DOWNTO 0);
		ov_set_resetn_dds				: OUT  	unsigned (C_DATA_WIDTH - 1 DOWNTO 0);
		ov_set_gradient_x				: OUT  	unsigned (C_DATA_WIDTH - 1 DOWNTO 0);
		ov_set_gradient_y				: OUT  	unsigned (C_DATA_WIDTH - 1 DOWNTO 0);
		ov_set_gradient_z				: OUT  	unsigned (C_DATA_WIDTH - 1 DOWNTO 0);		
		ov_set_gradient_x_ref			: OUT  	unsigned (C_DATA_WIDTH - 1 DOWNTO 0);
		ov_set_gradient_y_ref			: OUT  	unsigned (C_DATA_WIDTH - 1 DOWNTO 0);
		ov_set_gradient_z_ref			: OUT  	unsigned (C_DATA_WIDTH - 1 DOWNTO 0);
		ov_set_gradient_x_sweep_offset	: OUT	unsigned(C_DATA_WIDTH - 1 DOWNTO 0);
		ov_set_gradient_y_sweep_offset	: OUT 	unsigned(C_DATA_WIDTH - 1 DOWNTO 0);
		ov_set_gradient_z_sweep_offset	: OUT 	unsigned(C_DATA_WIDTH - 1 DOWNTO 0);		
		ov_set_gradient_sweep			: OUT 	unsigned (C_DATA_WIDTH - 1 DOWNTO 0)
        );
end fpga_pulse_mem;

architecture Behavioral of fpga_pulse_mem is
	-- number of sections that fit in the original 2**C_MEM_ADDR_WIDTH word address space (14 for 8 bit / 18 activities)
	CONSTANT C_NR_SECTIONS_MAX : integer := (2**C_MEM_ADDR_WIDTH) / C_NR_ACTIVITY;
	-- section address width (4 -> 16 entries, sections 0 .. 15)
	CONSTANT C_SEC_ADDR_WIDTH  : integer := integer(ceil(log2(real(C_NR_SECTIONS_MAX))));
	CONSTANT C_WORD_WIDTH      : integer := C_NR_ACTIVITY * C_DATA_WIDTH;

	TYPE t_ram IS ARRAY (0 TO 2**C_SEC_ADDR_WIDTH - 1) OF std_logic_vector(C_WORD_WIDTH - 1 DOWNTO 0);
	SIGNAL ram   : t_ram := (OTHERS => (OTHERS => '0'));
	SIGNAL wdata : std_logic_vector(C_WORD_WIDTH - 1 DOWNTO 0);
	SIGNAL rdata : std_logic_vector(C_WORD_WIDTH - 1 DOWNTO 0) := (OTHERS => '0');
	SIGNAL waddr, raddr : integer RANGE 0 TO 2**C_SEC_ADDR_WIDTH - 1;

	FUNCTION fld(w : std_logic_vector; k : integer) RETURN unsigned IS
	BEGIN
		RETURN unsigned(w((k + 1) * C_DATA_WIDTH - 1 DOWNTO k * C_DATA_WIDTH));
	END FUNCTION;
BEGIN
	waddr <= to_integer(iv_write_sel_section(C_SEC_ADDR_WIDTH - 1 DOWNTO 0));
	raddr <= to_integer(iv_read_sel_section(C_SEC_ADDR_WIDTH - 1 DOWNTO 0));

	-- pack all activities of one section into one word
	wdata((C_SECTION_TYPE         + 1) * C_DATA_WIDTH - 1 DOWNTO C_SECTION_TYPE         * C_DATA_WIDTH) <= std_logic_vector(iv_set_section_type);
	wdata((C_DELAY                + 1) * C_DATA_WIDTH - 1 DOWNTO C_DELAY                * C_DATA_WIDTH) <= std_logic_vector(iv_set_delay);
	wdata((C_SET_MUX              + 1) * C_DATA_WIDTH - 1 DOWNTO C_SET_MUX              * C_DATA_WIDTH) <= std_logic_vector(iv_set_mux);
	wdata((C_PHASE_OFFSET_CH0     + 1) * C_DATA_WIDTH - 1 DOWNTO C_PHASE_OFFSET_CH0     * C_DATA_WIDTH) <= std_logic_vector(iv_set_phase_ch0);
	wdata((C_FREQUENCY_OFFSET_CH0 + 1) * C_DATA_WIDTH - 1 DOWNTO C_FREQUENCY_OFFSET_CH0 * C_DATA_WIDTH) <= std_logic_vector(iv_set_frequency_ch0);
	wdata((C_PHASE_OFFSET_CH1     + 1) * C_DATA_WIDTH - 1 DOWNTO C_PHASE_OFFSET_CH1     * C_DATA_WIDTH) <= std_logic_vector(iv_set_phase_ch1);
	wdata((C_FREQUENCY_OFFSET_CH1 + 1) * C_DATA_WIDTH - 1 DOWNTO C_FREQUENCY_OFFSET_CH1 * C_DATA_WIDTH) <= std_logic_vector(iv_set_frequency_ch1);
	wdata((C_DDS_RESETN           + 1) * C_DATA_WIDTH - 1 DOWNTO C_DDS_RESETN           * C_DATA_WIDTH) <= std_logic_vector(iv_set_resetn_dds);
	wdata((C_X_GRADIENT           + 1) * C_DATA_WIDTH - 1 DOWNTO C_X_GRADIENT           * C_DATA_WIDTH) <= std_logic_vector(iv_set_gradient_x);
	wdata((C_Y_GRADIENT           + 1) * C_DATA_WIDTH - 1 DOWNTO C_Y_GRADIENT           * C_DATA_WIDTH) <= std_logic_vector(iv_set_gradient_y);
	wdata((C_Z_GRADIENT           + 1) * C_DATA_WIDTH - 1 DOWNTO C_Z_GRADIENT           * C_DATA_WIDTH) <= std_logic_vector(iv_set_gradient_z);
	wdata((C_X_GRADIENT_REF       + 1) * C_DATA_WIDTH - 1 DOWNTO C_X_GRADIENT_REF       * C_DATA_WIDTH) <= std_logic_vector(iv_set_gradient_x_ref);
	wdata((C_Y_GRADIENT_REF       + 1) * C_DATA_WIDTH - 1 DOWNTO C_Y_GRADIENT_REF       * C_DATA_WIDTH) <= std_logic_vector(iv_set_gradient_y_ref);
	wdata((C_Z_GRADIENT_REF       + 1) * C_DATA_WIDTH - 1 DOWNTO C_Z_GRADIENT_REF       * C_DATA_WIDTH) <= std_logic_vector(iv_set_gradient_z_ref);
	wdata((C_X_GRADIENT_OFFSET    + 1) * C_DATA_WIDTH - 1 DOWNTO C_X_GRADIENT_OFFSET    * C_DATA_WIDTH) <= std_logic_vector(iv_set_gradient_x_sweep_offset);
	wdata((C_Y_GRADIENT_OFFSET    + 1) * C_DATA_WIDTH - 1 DOWNTO C_Y_GRADIENT_OFFSET    * C_DATA_WIDTH) <= std_logic_vector(iv_set_gradient_y_sweep_offset);
	wdata((C_Z_GRADIENT_OFFSET    + 1) * C_DATA_WIDTH - 1 DOWNTO C_Z_GRADIENT_OFFSET    * C_DATA_WIDTH) <= std_logic_vector(iv_set_gradient_z_sweep_offset);
	wdata((C_GRADIENT_SWEEP       + 1) * C_DATA_WIDTH - 1 DOWNTO C_GRADIENT_SWEEP       * C_DATA_WIDTH) <= std_logic_vector(iv_set_gradient_sweep);

	-- simple dual port RAM: one write port, one synchronous read port (read-before-write)
	proc_ram : PROCESS (clk)
	BEGIN
		IF rising_edge(clk) THEN
			IF (i_wr_en = '1') THEN
				ram(waddr) <= wdata;
			END IF;
			rdata <= ram(raddr);
		END IF;
	END PROCESS;

	ov_section_type					<=	fld(rdata, C_SECTION_TYPE);
	ov_set_delay					<=	fld(rdata, C_DELAY);
	ov_set_mux						<=	fld(rdata, C_SET_MUX);
	ov_set_phase_ch0				<=	fld(rdata, C_PHASE_OFFSET_CH0);
	ov_set_frequency_ch0			<=	fld(rdata, C_FREQUENCY_OFFSET_CH0);
	ov_set_phase_ch1				<=	fld(rdata, C_PHASE_OFFSET_CH1);
	ov_set_frequency_ch1			<=	fld(rdata, C_FREQUENCY_OFFSET_CH1);
	ov_set_resetn_dds				<=	fld(rdata, C_DDS_RESETN);
	ov_set_gradient_x				<=	fld(rdata, C_X_GRADIENT);
	ov_set_gradient_y				<=	fld(rdata, C_Y_GRADIENT);
	ov_set_gradient_z				<=	fld(rdata, C_Z_GRADIENT);
	ov_set_gradient_x_ref			<=	fld(rdata, C_X_GRADIENT_REF);
	ov_set_gradient_y_ref			<=	fld(rdata, C_Y_GRADIENT_REF);
	ov_set_gradient_z_ref			<=	fld(rdata, C_Z_GRADIENT_REF);
	ov_set_gradient_x_sweep_offset	<=	fld(rdata, C_X_GRADIENT_OFFSET);
	ov_set_gradient_y_sweep_offset	<=	fld(rdata, C_Y_GRADIENT_OFFSET);
	ov_set_gradient_z_sweep_offset	<=	fld(rdata, C_Z_GRADIENT_OFFSET);
	ov_set_gradient_sweep			<=	fld(rdata, C_GRADIENT_SWEEP);
end Behavioral;
