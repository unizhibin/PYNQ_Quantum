----------------------------------------------------------------------------------
-- Company: University of Stuttgart
-- Engineer: Zhibin Zhao
-- 
-- Create Date: 14.07.2022 13:03:12
-- Design Name: 
-- Module Name: fpga_tracing_array_stream - Behavioral
-- Project Name: nmr tracing
-- Target Devices: 
-- Tool Versions: 
-- Description: 
-- 
-- Dependencies: 
-- 
-- Revision:
-- Revision 0.01 - File Created
-- Additional Comments:
-- 
----------------------------------------------------------------------------------
library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;
use work.fpga_tracing_pkg.ALL;

entity fpga_tracing_array_stream is
  Port 
	(
		clk 					: IN std_logic;
		i_sample_clk			: IN std_logic;
		iv_sample_stream 		: IN t_tracing_analog_data_signals(C_NR_ANALOG_CHAN - 1 DOWNTO 0);			  	-- output data to streaming interface	
		o_sample_clk			: OUT std_logic;
		ov_sample_stream		: OUT std_logic_vector(C_STREAM_DATA_WIDTH - 1 DOWNTO 0 )
	);
end fpga_tracing_array_stream;

architecture Behavioral of fpga_tracing_array_stream is

begin
	PROCE_ARRAYTOSTREAM: PROCESS(clk)
		BEGIN
			IF rising_edge(clk) then				
				FOR I IN 0 TO C_STREAM_NR_SAMPLE - 1 loop 
					ov_sample_stream((I + 1)*C_DATA_WIDTH - 1 DOWNTO I * C_DATA_WIDTH ) <=
					std_logic_vector(iv_sample_stream(I));
				END LOOP;
				o_sample_clk <= i_sample_clk;
			END IF;
		END PROCESS;
end Behavioral;
