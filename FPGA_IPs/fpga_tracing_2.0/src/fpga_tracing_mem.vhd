----------------------------------------------------------------------------------
-- Company: universty of stuttgart (IIS)
-- Engineer: Zhibin Zhao
-- 
-- Create Date: 12.07.2022 17:21:48
-- Design Name: memory of tracing system using BRAM
-- Module Name: fpga_tracing_mem - Behavioral
-- Project Name: NMR EPR pulse tracing 
-- Target Devices: 
-- Tool Versions: 2020.2 vivado
-- Description: 
-- 
-- Dependencies: 
-- 
-- Revision:
-- Revision 0.01 - File Created
-- Additional Comments:
-- Zhibin add streaming interface for dma readout from 
----------------------------------------------------------------------------------

LIBRARY IEEE;
USE IEEE.STD_LOGIC_1164.ALL;
USE ieee.numeric_std.ALL;

USE work.fpga_tracing_pkg.ALL;

-- Uncomment the following library declaration if instantiating
-- any Xilinx primitives in this code.
-- library UNISIM;
-- use UNISIM.VComponents.all;


ENTITY fpga_tracing_mem IS
    PORT (
			clk        		  : IN  std_logic;
			iv_data    		  : IN  std_logic_vector(C_DATA_WIDTH - 1 DOWNTO 0);
			iv_rd_addr 		  : IN  unsigned (C_MEM_ADDR_WIDTH - 1 DOWNTO 0); 
			iv_wr_addr 		  : IN  unsigned (C_MEM_ADDR_WIDTH - 1 DOWNTO 0);
			i_wr_en    		  : IN  std_logic;
			ov_q			  : OUT std_logic_vector(C_DATA_WIDTH - 1 DOWNTO 0)
        );
END fpga_tracing_mem;


ARCHITECTURE rtl OF fpga_tracing_mem IS

    TYPE t_ram IS ARRAY (2**C_MEM_ADDR_WIDTH - 1 DOWNTO 0) OF std_logic_vector(C_DATA_WIDTH - 1 DOWNTO 0);

    FUNCTION f_init_mem
        RETURN t_ram
    IS
        VARIABLE
            v_init_data
            : t_ram;
    BEGIN
        FOR i IN 0 TO 2**C_MEM_ADDR_WIDTH - 1 LOOP
            v_init_data(i) := std_logic_vector(std_logic_vector(to_signed(i + 1000, v_init_data(i)'length)));
        END LOOP;

        RETURN v_init_data;
    END f_init_mem;

    SIGNAL
        ram
        : t_ram := f_init_mem;
    SIGNAL
        q_i
        : std_logic_vector (C_DATA_WIDTH - 1 DOWNTO 0) := (OTHERS => '0');
		
BEGIN
-- RAM with seperate read and write address signals
	

		proc_ram : PROCESS(clk)
		BEGIN
			IF rising_edge(clk) THEN
				IF (i_wr_en = '1') THEN
					ram(to_integer(iv_wr_addr)) <= iv_data;
				END IF;			
				q_i <= ram(to_integer(iv_rd_addr));				
			END IF;	
		END PROCESS;
		
    ov_q <= q_i;
	
END rtl;

