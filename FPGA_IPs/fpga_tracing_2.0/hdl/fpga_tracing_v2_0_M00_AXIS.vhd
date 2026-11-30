----------------------------------------------------------------------------------
-- Company: universty of stuttgart (IIS)
-- Engineer: Zhibin Zhao
-- 
-- Create Date: 2022/07/06 15:06:41
-- Design Name: NMR tracing 
-- Module Name: 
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
-- Version 2.0 fixed bug for count tx_en
----------------------------------------------------------------------------------

library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;
use work.fpga_tracing_pkg.ALL;

entity fpga_tracing_v2_0_M00_AXIS is

	generic (
		-- Users to add parameters here
		C_S_AXI_DATA_WIDTH	: integer	:= 32;
		-- User parameters ends
		-- Do not modify the parameters beyond this line

		-- Width of S_AXIS address bus. The slave accepts the read and write addresses of width C_M_AXIS_TDATA_WIDTH.
		C_M_AXIS_TDATA_WIDTH	: integer	:= 64
	);
	
	port 
	(
		-- Users to add ports here
		iv_sample_stream 				: in t_tracing_analog_data_signals(C_NR_ANALOG_CHAN - 1 downto 0);			  	-- output data to streaming interface	
		i_sample_clk					: in std_logic;
		i_start_stream					: in std_logic;
		iv_nr_rx_pulse					: in std_logic_vector(C_S_AXI_DATA_WIDTH - 1 downto 0);
		o_auto_trigger 					: out std_logic;
		i_busy							: in std_logic;
		iv_nr_sample					: in std_logic_vector(C_S_AXI_DATA_WIDTH - 1 downto 0);
		i_trigger						: in std_logic;
		i_type_stream					: in std_logic;
		ov_rest_samples					: out std_logic_vector(C_S_AXI_DATA_WIDTH - 1 downto 0);
		o_stream_busy					: out std_logic;		
		-- User ports ends
		-- Do not modify the ports beyond this line

		-- Global ports
		M_AXIS_ACLK		: in std_logic;
		-- 
		M_AXIS_ARESETN	: in std_logic;
		-- Master Stream Ports. TVALID indicates that the master is driving a valid transfer, A transfer takes place when both TVALID and TREADY are asserted. 
		M_AXIS_TVALID	: out std_logic;
		-- TDATA is the primary payload that is used to provide the data that is passing across the interface from the master.
		M_AXIS_TDATA	: out std_logic_vector(C_M_AXIS_TDATA_WIDTH-1 downto 0);
		-- TSTRB is the byte qualifier that indicates whether the content of the associated byte of TDATA is processed as a data byte or a position byte.
		M_AXIS_TSTRB	: out std_logic_vector((C_M_AXIS_TDATA_WIDTH/8)-1 downto 0);
		-- TLAST indicates the boundary of a packet.
		M_AXIS_TLAST	: out std_logic;
		-- TREADY indicates that the slave can accept a transfer in the current cycle.
		M_AXIS_TREADY	: in std_logic
	);
	
end fpga_tracing_v2_0_M00_AXIS;

architecture implementation of fpga_tracing_v2_0_M00_AXIS is                                  
                                                                               
	signal sample_clk_i,auto_trigger_i : std_logic := '0';
	signal sample_stream_i :std_logic_vector(C_STREAM_DATA_WIDTH - 1 DOWNTO 0):= (others => '0');

begin
	-- I/O Connections assignments
	M_AXIS_TSTRB	<= (others => '1');
	inst_data_forming: ENTITY work.fpga_tracing_array_stream(Behavioral)
	
		PORT MAP
		(
			clk => M_AXIS_ACLK,
			i_sample_clk => i_sample_clk,
			iv_sample_stream => iv_sample_stream,
			o_sample_clk	=> sample_clk_i,
			ov_sample_stream => sample_stream_i
		);

	inst_stream_cu: ENTITY work.fpga_master_stream_cu(Behavioral)
	
		GENERIC MAP 
		(
			C_S_AXI_DATA_WIDTH		=> C_S_AXI_DATA_WIDTH
		)		
		
		PORT MAP
		(
			clk => M_AXIS_ACLK, -- clock input 
			rstn => M_AXIS_ARESETN,
			i_start_stream => i_start_stream,
			iv_analog_stream => sample_stream_i, -- analog stream
			i_sample_clk => sample_clk_i, -- write enable for memory
			i_busy => i_busy, -- control signal input busy to generate auto trigger  if not busy and data package not finish will auto trigger 
			iv_nr_rx_pulse => iv_nr_rx_pulse, --config the number of sample package (Max Bytes see document of xilinx dma 2^26 Bytes)
			i_master_ready => M_AXIS_TREADY,
			ov_analog_stream => M_AXIS_TDATA, -- analog stream
			o_valid => M_AXIS_TVALID,
			o_tlast => M_AXIS_TLAST,
			o_auto_trigger => o_auto_trigger,
			i_trigger => i_trigger,
			i_type_stream => i_type_stream,
			iv_nr_sample => iv_nr_sample, -- input set the number of sample
			ov_rest_samples => ov_rest_samples,
			o_stream_busy => o_stream_busy
		);
	
end implementation;
