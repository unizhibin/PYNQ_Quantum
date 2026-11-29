----------------------------------------------------------------------------------
-- Company: University of Stuttgart (IIS)
-- Engineer: Zhibin Zhao
--  
-- Create Date: 2022/06/17
-- Design Name: 
-- Module Name: fpga_NMR_sequence_generator_v1_0 - Behavioral
-- Project Name: NMR EPR pulse generator 
-- Target Devices: ZCU104
-- Tool Versions: 2019.1 vivado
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

USE work.fpga_pulse_gen_pkg.ALL;

entity fpga_pulse_generator_v1_0_S00_AXI is
	generic (
		-- Users to add parameters here
		C_S_NR_SECTIONS		: integer 	:= 3 ;
		C_GRADIENT_DAC_WIDTH	: integer 	:= 14;		
		-- User parameters ends
		-- Do not modify the parameters beyond this line

		-- Width of S_AXI data bus
		C_S_AXI_DATA_WIDTH	: integer	:= 32;
		-- Width of S_AXI address bus
		C_S_AXI_ADDR_WIDTH	: integer	:= 7
	);
	port (
		-- Users to add ports here
		o_tx_pulse								: OUT std_logic; 	--tx pulse
		o_rx_pulse								: OUT std_logic; 	--rx pulse			
		o_ext_trigger							: OUT std_logic;
		o_modulation_trigger					: OUT std_logic;
		ov_config_dds_data_ch0					: OUT std_logic_vector(C_DDS_CONFIG_DATA_WIDTH - 1 DOWNTO 0); -- DDS config data output
		o_config_tvalid_ch0						: OUT std_logic; -- DDS valid signal output		
		ov_config_dds_data_ch1					: OUT std_logic_vector(C_DDS_CONFIG_DATA_WIDTH - 1 DOWNTO 0); -- DDS config data output	
		o_config_tvalid_ch1						: OUT std_logic; -- DDS valid signal output	
		o_dds_rstn								: OUT std_logic; 		
		o_mux_ch								: OUT std_logic;
		o_pulse_gen_led							: OUT std_logic;
		ov_gradient_x							: OUT std_logic_vector(C_GRADIENT_DAC_WIDTH - 1 DOWNTO 0 );
		ov_gradient_y							: OUT std_logic_vector(C_GRADIENT_DAC_WIDTH - 1 DOWNTO 0 );
		ov_gradient_z							: OUT std_logic_vector(C_GRADIENT_DAC_WIDTH - 1 DOWNTO 0 );
		ov_gradient_x_ref						: OUT std_logic_vector(C_GRADIENT_DAC_WIDTH - 1 DOWNTO 0 );
		ov_gradient_y_ref						: OUT std_logic_vector(C_GRADIENT_DAC_WIDTH - 1 DOWNTO 0 );
		ov_gradient_z_ref						: OUT std_logic_vector(C_GRADIENT_DAC_WIDTH - 1 DOWNTO 0 );
		o_gradient_tvalid						: OUT std_logic;		
		-- User ports ends
		-- Do not modify the ports beyond this line

		-- Global Clock Signal
		S_AXI_ACLK	: in std_logic;
		-- Global Reset Signal. This Signal is Active LOW
		S_AXI_ARESETN	: in std_logic;
		-- Write address (issued by master, acceped by Slave)
		S_AXI_AWADDR	: in std_logic_vector(C_S_AXI_ADDR_WIDTH-1 downto 0);
		-- Write channel Protection type. This signal indicates the
    		-- privilege and security level of the transaction, and whether
    		-- the transaction is a data access or an instruction access.
		S_AXI_AWPROT	: in std_logic_vector(2 downto 0);
		-- Write address valid. This signal indicates that the master signaling
    		-- valid write address and control information.
		S_AXI_AWVALID	: in std_logic;
		-- Write address ready. This signal indicates that the slave is ready
    		-- to accept an address and associated control signals.
		S_AXI_AWREADY	: out std_logic;
		-- Write data (issued by master, acceped by Slave) 
		S_AXI_WDATA	: in std_logic_vector(C_S_AXI_DATA_WIDTH-1 downto 0);
		-- Write strobes. This signal indicates which byte lanes hold
    		-- valid data. There is one write strobe bit for each eight
    		-- bits of the write data bus.    
		S_AXI_WSTRB	: in std_logic_vector((C_S_AXI_DATA_WIDTH/8)-1 downto 0);
		-- Write valid. This signal indicates that valid write
    		-- data and strobes are available.
		S_AXI_WVALID	: in std_logic;
		-- Write ready. This signal indicates that the slave
    		-- can accept the write data.
		S_AXI_WREADY	: out std_logic;
		-- Write response. This signal indicates the status
    		-- of the write transaction.
		S_AXI_BRESP	: out std_logic_vector(1 downto 0);
		-- Write response valid. This signal indicates that the channel
    		-- is signaling a valid write response.
		S_AXI_BVALID	: out std_logic;
		-- Response ready. This signal indicates that the master
    		-- can accept a write response.
		S_AXI_BREADY	: in std_logic;
		-- Read address (issued by master, acceped by Slave)
		S_AXI_ARADDR	: in std_logic_vector(C_S_AXI_ADDR_WIDTH-1 downto 0);
		-- Protection type. This signal indicates the privilege
    		-- and security level of the transaction, and whether the
    		-- transaction is a data access or an instruction access.
		S_AXI_ARPROT	: in std_logic_vector(2 downto 0);
		-- Read address valid. This signal indicates that the channel
    		-- is signaling valid read address and control information.
		S_AXI_ARVALID	: in std_logic;
		-- Read address ready. This signal indicates that the slave is
    		-- ready to accept an address and associated control signals.
		S_AXI_ARREADY	: out std_logic;
		-- Read data (issued by slave)
		S_AXI_RDATA	: out std_logic_vector(C_S_AXI_DATA_WIDTH-1 downto 0);
		-- Read response. This signal indicates the status of the
    		-- read transfer.
		S_AXI_RRESP	: out std_logic_vector(1 downto 0);
		-- Read valid. This signal indicates that the channel is
    		-- signaling the required read data.
		S_AXI_RVALID	: out std_logic;
		-- Read ready. This signal indicates that the master can
    		-- accept the read data and response information.
		S_AXI_RREADY	: in std_logic
	);
end fpga_pulse_generator_v1_0_S00_AXI;

architecture arch_imp of fpga_pulse_generator_v1_0_S00_AXI is

	-- AXI4LITE signals
	signal axi_awaddr	: std_logic_vector(C_S_AXI_ADDR_WIDTH-1 downto 0);
	signal axi_awready	: std_logic;
	signal axi_wready	: std_logic;
	signal axi_bresp	: std_logic_vector(1 downto 0);
	signal axi_bvalid	: std_logic;
	signal axi_araddr	: std_logic_vector(C_S_AXI_ADDR_WIDTH-1 downto 0);
	signal axi_arready	: std_logic;
	signal axi_rdata	: std_logic_vector(C_S_AXI_DATA_WIDTH-1 downto 0);
	signal axi_rresp	: std_logic_vector(1 downto 0);
	signal axi_rvalid	: std_logic;

	-- Example-specific design signals
	-- local parameter for addressing 32 bit / 64 bit C_S_AXI_DATA_WIDTH
	-- ADDR_LSB is used for addressing 32/64 bit registers/memories
	-- ADDR_LSB = 2 for 32 bits (n downto 2)
	-- ADDR_LSB = 3 for 64 bits (n downto 3)
	constant ADDR_LSB  : integer := (C_S_AXI_DATA_WIDTH/32)+ 1;
	constant OPT_MEM_ADDR_BITS : integer := 4;
	------------------------------------------------
	---- Signals for user logic register space example
	--------------------------------------------------
	---- Number of Slave Registers 256
	signal slv_reg0_sequence_generator_en :std_logic_vector(C_S_AXI_DATA_WIDTH-1 downto 0);
	signal slv_reg1_set_nr_sections	:std_logic_vector(C_S_AXI_DATA_WIDTH-1 downto 0);
	signal slv_reg2_write_sel_section	:std_logic_vector(C_S_AXI_DATA_WIDTH-1 downto 0);
	signal slv_reg3_set_section_type	:std_logic_vector(C_S_AXI_DATA_WIDTH-1 downto 0);
	signal slv_reg4_set_delay	:std_logic_vector(C_S_AXI_DATA_WIDTH-1 downto 0);
	signal slv_reg5_set_mux	:std_logic_vector(C_S_AXI_DATA_WIDTH-1 downto 0);
	signal slv_reg6_set_start_repeat_pointer	:std_logic_vector(C_S_AXI_DATA_WIDTH-1 downto 0);
	signal slv_reg7_set_end_repeat_pointer	:std_logic_vector(C_S_AXI_DATA_WIDTH-1 downto 0);
	signal slv_reg8_set_cycle_repetition_number	:std_logic_vector(C_S_AXI_DATA_WIDTH-1 downto 0);
	signal slv_reg9_set_experiment_repetition_number	:std_logic_vector(C_S_AXI_DATA_WIDTH-1 downto 0);
	signal slv_reg10_set_phase_ch0	:std_logic_vector(C_S_AXI_DATA_WIDTH-1 downto 0);
	signal slv_reg11_set_frequency_ch0	:std_logic_vector(C_S_AXI_DATA_WIDTH-1 downto 0);
	signal slv_reg12_set_phase_ch1	:std_logic_vector(C_S_AXI_DATA_WIDTH-1 downto 0);
	signal slv_reg13_set_frequency_ch1	:std_logic_vector(C_S_AXI_DATA_WIDTH-1 downto 0);
	signal slv_reg14_set_resetn_dds	:std_logic_vector(C_S_AXI_DATA_WIDTH-1 downto 0);
	signal slv_reg15_busy	:std_logic_vector(C_S_AXI_DATA_WIDTH-1 downto 0);
	signal slv_reg16_data_ready	:std_logic_vector(C_S_AXI_DATA_WIDTH-1 downto 0);
	signal slv_reg17_nr_dds_ch	:std_logic_vector(C_S_AXI_DATA_WIDTH-1 downto 0);
	signal slv_reg18_mem_depth	:std_logic_vector(C_S_AXI_DATA_WIDTH-1 downto 0);
	signal slv_reg19_nr_activity	:std_logic_vector(C_S_AXI_DATA_WIDTH-1 downto 0);
	signal slv_reg20_led	:std_logic_vector(C_S_AXI_DATA_WIDTH-1 downto 0);
	--Version 2.0 add gradient control
	signal slv_reg21_gradient_x	:std_logic_vector(C_S_AXI_DATA_WIDTH-1 downto 0);
	signal slv_reg22_gradient_y	:std_logic_vector(C_S_AXI_DATA_WIDTH-1 downto 0);
	signal slv_reg23_gradient_z	:std_logic_vector(C_S_AXI_DATA_WIDTH-1 downto 0);
	signal slv_reg24_gradient_x_ref	:std_logic_vector(C_S_AXI_DATA_WIDTH-1 downto 0);
	signal slv_reg25_gradient_y_ref	:std_logic_vector(C_S_AXI_DATA_WIDTH-1 downto 0);
	signal slv_reg26_gradient_z_ref	:std_logic_vector(C_S_AXI_DATA_WIDTH-1 downto 0);
	signal slv_reg27_commit_section	:std_logic_vector(C_S_AXI_DATA_WIDTH-1 downto 0);
	signal slv_reg28_readback_section	:std_logic_vector(C_S_AXI_DATA_WIDTH-1 downto 0);
	signal slv_reg29_readback_word	:std_logic_vector(C_S_AXI_DATA_WIDTH-1 downto 0);
	signal slv_reg30_readback_data	:std_logic_vector(C_S_AXI_DATA_WIDTH-1 downto 0);
	signal section_commit_pulse	:std_logic := '0';
	signal slv_reg31_trigger_mode	:std_logic_vector(C_S_AXI_DATA_WIDTH-1 downto 0);
	signal slv_reg_rden	: std_logic;
	signal slv_reg_wren	: std_logic;
	signal reg_data_out	: std_logic_vector(C_S_AXI_DATA_WIDTH-1 downto 0);
	signal byte_index	: integer;
	signal aw_en	: std_logic;
	signal 	gradient_x,
			gradient_y,
			gradient_z,
			gradient_x_ref,
			gradient_y_ref,
			gradient_z_ref : std_logic_vector(C_S_AXI_DATA_WIDTH-1 downto 0):= (others => '0');

begin
	-- I/O Connections assignments

	S_AXI_AWREADY	<= axi_awready;
	S_AXI_WREADY	<= axi_wready;
	S_AXI_BRESP		<= axi_bresp;
	S_AXI_BVALID	<= axi_bvalid;
	S_AXI_ARREADY	<= axi_arready;
	S_AXI_RDATA		<= axi_rdata;
	S_AXI_RRESP		<= axi_rresp;
	S_AXI_RVALID	<= axi_rvalid;
	-- Implement axi_awready generation
	-- axi_awready is asserted for one S_AXI_ACLK clock cycle when both
	-- S_AXI_AWVALID and S_AXI_WVALID are asserted. axi_awready is
	-- de-asserted when reset is low.

	process (S_AXI_ACLK)
	begin
	  if rising_edge(S_AXI_ACLK) then 
	    if S_AXI_ARESETN = '0' then
	      axi_awready <= '0';
	      aw_en <= '1';
	    else
	      if (axi_awready = '0' and S_AXI_AWVALID = '1' and S_AXI_WVALID = '1' and aw_en = '1') then
	        -- slave is ready to accept write address when
	        -- there is a valid write address and write data
	        -- on the write address and data bus. This design 
	        -- expects no outstanding transactions. 
	           axi_awready <= '1';
	           aw_en <= '0';
	        elsif (S_AXI_BREADY = '1' and axi_bvalid = '1') then
	           aw_en <= '1';
	           axi_awready <= '0';
	      else
	        axi_awready <= '0';
	      end if;
	    end if;
	  end if;
	end process;

	-- Implement axi_awaddr latching
	-- This process is used to latch the address when both 
	-- S_AXI_AWVALID and S_AXI_WVALID are valid. 

	process (S_AXI_ACLK)
	begin
	  if rising_edge(S_AXI_ACLK) then 
	    if S_AXI_ARESETN = '0' then
	      axi_awaddr <= (others => '0');
	    else
	      if (axi_awready = '0' and S_AXI_AWVALID = '1' and S_AXI_WVALID = '1' and aw_en = '1') then
	        -- Write Address latching
	        axi_awaddr <= S_AXI_AWADDR;
	      end if;
	    end if;
	  end if;                   
	end process; 

	-- Implement axi_wready generation
	-- axi_wready is asserted for one S_AXI_ACLK clock cycle when both
	-- S_AXI_AWVALID and S_AXI_WVALID are asserted. axi_wready is 
	-- de-asserted when reset is low. 

	process (S_AXI_ACLK)
	begin
	  if rising_edge(S_AXI_ACLK) then 
	    if S_AXI_ARESETN = '0' then
	      axi_wready <= '0';
	    else
	      if (axi_wready = '0' and S_AXI_WVALID = '1' and S_AXI_AWVALID = '1' and aw_en = '1') then
	          -- slave is ready to accept write data when 
	          -- there is a valid write address and write data
	          -- on the write address and data bus. This design 
	          -- expects no outstanding transactions.           
	          axi_wready <= '1';
	      else
	        axi_wready <= '0';
	      end if;
	    end if;
	  end if;
	end process; 

	-- Implement memory mapped register select and write logic generation
	-- The write data is accepted and written to memory mapped registers when
	-- axi_awready, S_AXI_WVALID, axi_wready and S_AXI_WVALID are asserted. Write strobes are used to
	-- select byte enables of slave registers while writing.
	-- These registers are cleared when reset (active low) is applied.
	-- Slave register write enable is asserted when valid address and data are available
	-- and the slave is ready to accept the write address and write data.
	slv_reg_wren <= axi_wready and S_AXI_WVALID and axi_awready and S_AXI_AWVALID ;

	process (S_AXI_ACLK)
	variable loc_addr :std_logic_vector(OPT_MEM_ADDR_BITS downto 0); 
	begin
	  if rising_edge(S_AXI_ACLK) then 
	    if S_AXI_ARESETN = '0' then
	      slv_reg0_sequence_generator_en <= (others => '0');
	      slv_reg1_set_nr_sections <= (others => '0');
	      slv_reg2_write_sel_section <= (others => '0');
	      slv_reg3_set_section_type <= (others => '0');
	      slv_reg4_set_delay <= (others => '0');
	      slv_reg5_set_mux <= (others => '0');
	      slv_reg6_set_start_repeat_pointer <= (others => '0');
	      slv_reg7_set_end_repeat_pointer <= (others => '0');
	      slv_reg8_set_cycle_repetition_number <= (others => '0');
	      slv_reg9_set_experiment_repetition_number <= (others => '0');
	      slv_reg10_set_phase_ch0 <= (others => '0');
	      slv_reg11_set_frequency_ch0 <= (others => '0');
	      slv_reg12_set_phase_ch1 <= (others => '0');
	      slv_reg13_set_frequency_ch1 <= (others => '0');
	      slv_reg14_set_resetn_dds <= (others => '0');
--	      slv_reg15_busy(0) <= (others => '0');
--	      slv_reg16_data_ready(0) <= (others => '0');
--	      slv_reg17_nr_dds_ch <= (others => '0');
--	      slv_reg18_mem_depth <= (others => '0');
--	      slv_reg19_nr_activity <= (others => '0');
	      slv_reg20_led <= (others => '0');
	      slv_reg21_gradient_x <= (others => '0');
	      slv_reg22_gradient_y <= (others => '0');
	      slv_reg23_gradient_z <= (others => '0');
	      slv_reg24_gradient_x_ref <= (others => '0');
	      slv_reg25_gradient_y_ref <= (others => '0');
	      slv_reg26_gradient_z_ref <= (others => '0');
	      slv_reg27_commit_section <= (others => '0');
	      slv_reg28_readback_section <= (others => '0');
	      slv_reg29_readback_word <= (others => '0');
	      section_commit_pulse <= '0';
	      slv_reg31_trigger_mode <= (others => '0');
	    else
	      section_commit_pulse <= '0';
	      loc_addr := axi_awaddr(ADDR_LSB + OPT_MEM_ADDR_BITS downto ADDR_LSB);
	      if (slv_reg_wren = '1') then
	        case loc_addr is
	          when b"00000" =>
	            for byte_index in 0 to (C_S_AXI_DATA_WIDTH/8-1) loop
	              if ( S_AXI_WSTRB(byte_index) = '1' ) then
	                -- Respective byte enables are asserted as per write strobes                   
	                -- slave registor 0
	                slv_reg0_sequence_generator_en(byte_index*8+7 downto byte_index*8) <= S_AXI_WDATA(byte_index*8+7 downto byte_index*8);
	              end if;
	            end loop;
	          when b"00001" =>
	            for byte_index in 0 to (C_S_AXI_DATA_WIDTH/8-1) loop
	              if ( S_AXI_WSTRB(byte_index) = '1' ) then
	                -- Respective byte enables are asserted as per write strobes                   
	                -- slave registor 1
	                slv_reg1_set_nr_sections(byte_index*8+7 downto byte_index*8) <= S_AXI_WDATA(byte_index*8+7 downto byte_index*8);
	              end if;
	            end loop;
	          when b"00010" =>
	            for byte_index in 0 to (C_S_AXI_DATA_WIDTH/8-1) loop
	              if ( S_AXI_WSTRB(byte_index) = '1' ) then
	                -- Respective byte enables are asserted as per write strobes                   
	                -- slave registor 2
	                slv_reg2_write_sel_section(byte_index*8+7 downto byte_index*8) <= S_AXI_WDATA(byte_index*8+7 downto byte_index*8);
	              end if;
	            end loop;
	          when b"00011" =>
	            for byte_index in 0 to (C_S_AXI_DATA_WIDTH/8-1) loop
	              if ( S_AXI_WSTRB(byte_index) = '1' ) then
	                -- Respective byte enables are asserted as per write strobes                   
	                -- slave registor 3
	                slv_reg3_set_section_type(byte_index*8+7 downto byte_index*8) <= S_AXI_WDATA(byte_index*8+7 downto byte_index*8);
	              end if;
	            end loop;
	          when b"00100" =>
	            for byte_index in 0 to (C_S_AXI_DATA_WIDTH/8-1) loop
	              if ( S_AXI_WSTRB(byte_index) = '1' ) then
	                -- Respective byte enables are asserted as per write strobes                   
	                -- slave registor 4
	                slv_reg4_set_delay(byte_index*8+7 downto byte_index*8) <= S_AXI_WDATA(byte_index*8+7 downto byte_index*8);
	              end if;
	            end loop;
	          when b"00101" =>
	            for byte_index in 0 to (C_S_AXI_DATA_WIDTH/8-1) loop
	              if ( S_AXI_WSTRB(byte_index) = '1' ) then
	                -- Respective byte enables are asserted as per write strobes                   
	                -- slave registor 5
	                slv_reg5_set_mux(byte_index*8+7 downto byte_index*8) <= S_AXI_WDATA(byte_index*8+7 downto byte_index*8);
	              end if;
	            end loop;
	          when b"00110" =>
	            for byte_index in 0 to (C_S_AXI_DATA_WIDTH/8-1) loop
	              if ( S_AXI_WSTRB(byte_index) = '1' ) then
	                -- Respective byte enables are asserted as per write strobes                   
	                -- slave registor 6
	                slv_reg6_set_start_repeat_pointer(byte_index*8+7 downto byte_index*8) <= S_AXI_WDATA(byte_index*8+7 downto byte_index*8);
	              end if;
	            end loop;
	          when b"00111" =>
	            for byte_index in 0 to (C_S_AXI_DATA_WIDTH/8-1) loop
	              if ( S_AXI_WSTRB(byte_index) = '1' ) then
	                -- Respective byte enables are asserted as per write strobes                   
	                -- slave registor 7
	                slv_reg7_set_end_repeat_pointer(byte_index*8+7 downto byte_index*8) <= S_AXI_WDATA(byte_index*8+7 downto byte_index*8);
	              end if;
	            end loop;
	          when b"01000" =>
	            for byte_index in 0 to (C_S_AXI_DATA_WIDTH/8-1) loop
	              if ( S_AXI_WSTRB(byte_index) = '1' ) then
	                -- Respective byte enables are asserted as per write strobes                   
	                -- slave registor 8
	                slv_reg8_set_cycle_repetition_number(byte_index*8+7 downto byte_index*8) <= S_AXI_WDATA(byte_index*8+7 downto byte_index*8);
	              end if;
	            end loop;
	          when b"01001" =>
	            for byte_index in 0 to (C_S_AXI_DATA_WIDTH/8-1) loop
	              if ( S_AXI_WSTRB(byte_index) = '1' ) then
	                -- Respective byte enables are asserted as per write strobes                   
	                -- slave registor 9
	                slv_reg9_set_experiment_repetition_number(byte_index*8+7 downto byte_index*8) <= S_AXI_WDATA(byte_index*8+7 downto byte_index*8);
	              end if;
	            end loop;
	          when b"01010" =>
	            for byte_index in 0 to (C_S_AXI_DATA_WIDTH/8-1) loop
	              if ( S_AXI_WSTRB(byte_index) = '1' ) then
	                -- Respective byte enables are asserted as per write strobes                   
	                -- slave registor 10
	                slv_reg10_set_phase_ch0(byte_index*8+7 downto byte_index*8) <= S_AXI_WDATA(byte_index*8+7 downto byte_index*8);
	              end if;
	            end loop;
	          when b"01011" =>
	            for byte_index in 0 to (C_S_AXI_DATA_WIDTH/8-1) loop
	              if ( S_AXI_WSTRB(byte_index) = '1' ) then
	                -- Respective byte enables are asserted as per write strobes                   
	                -- slave registor 11
	                slv_reg11_set_frequency_ch0(byte_index*8+7 downto byte_index*8) <= S_AXI_WDATA(byte_index*8+7 downto byte_index*8);
	              end if;
	            end loop;
	          when b"01100" =>
	            for byte_index in 0 to (C_S_AXI_DATA_WIDTH/8-1) loop
	              if ( S_AXI_WSTRB(byte_index) = '1' ) then
	                -- Respective byte enables are asserted as per write strobes                   
	                -- slave registor 12
	                slv_reg12_set_phase_ch1(byte_index*8+7 downto byte_index*8) <= S_AXI_WDATA(byte_index*8+7 downto byte_index*8);
	              end if;
	            end loop;
	          when b"01101" =>
	            for byte_index in 0 to (C_S_AXI_DATA_WIDTH/8-1) loop
	              if ( S_AXI_WSTRB(byte_index) = '1' ) then
	                -- Respective byte enables are asserted as per write strobes                   
	                -- slave registor 13
	                slv_reg13_set_frequency_ch1(byte_index*8+7 downto byte_index*8) <= S_AXI_WDATA(byte_index*8+7 downto byte_index*8);
	              end if;
	            end loop;
	          when b"01110" =>
	            for byte_index in 0 to (C_S_AXI_DATA_WIDTH/8-1) loop
	              if ( S_AXI_WSTRB(byte_index) = '1' ) then
	                -- Respective byte enables are asserted as per write strobes                   
	                -- slave registor 14
	                slv_reg14_set_resetn_dds(byte_index*8+7 downto byte_index*8) <= S_AXI_WDATA(byte_index*8+7 downto byte_index*8);
	              end if;
	            end loop;
	          -- when b"01111" =>
	            -- for byte_index in 0 to (C_S_AXI_DATA_WIDTH/8-1) loop
	              -- if ( S_AXI_WSTRB(byte_index) = '1' ) then
	                -- -- Respective byte enables are asserted as per write strobes                   
	                -- -- slave registor 15
	                -- slv_reg15_busy(0)(byte_index*8+7 downto byte_index*8) <= S_AXI_WDATA(byte_index*8+7 downto byte_index*8);
	              -- end if;
	            -- end loop;
	          -- when b"10000" =>
	            -- for byte_index in 0 to (C_S_AXI_DATA_WIDTH/8-1) loop
	              -- if ( S_AXI_WSTRB(byte_index) = '1' ) then
	                -- -- Respective byte enables are asserted as per write strobes                   
	                -- -- slave registor 16
	                -- slv_reg16_data_ready(0)(byte_index*8+7 downto byte_index*8) <= S_AXI_WDATA(byte_index*8+7 downto byte_index*8);
	              -- end if;
	            -- end loop;
	          -- when b"10001" =>
	            -- for byte_index in 0 to (C_S_AXI_DATA_WIDTH/8-1) loop
	              -- if ( S_AXI_WSTRB(byte_index) = '1' ) then
	                -- -- Respective byte enables are asserted as per write strobes                   
	                -- -- slave registor 17
	                -- slv_reg17_nr_dds_ch(byte_index*8+7 downto byte_index*8) <= S_AXI_WDATA(byte_index*8+7 downto byte_index*8);
	              -- end if;
	            -- end loop;
	          -- when b"10010" =>
	            -- for byte_index in 0 to (C_S_AXI_DATA_WIDTH/8-1) loop
	              -- if ( S_AXI_WSTRB(byte_index) = '1' ) then
	                -- -- Respective byte enables are asserted as per write strobes                   
	                -- -- slave registor 18
	                -- slv_reg18_mem_depth(byte_index*8+7 downto byte_index*8) <= S_AXI_WDATA(byte_index*8+7 downto byte_index*8);
	              -- end if;
	            -- end loop;
	          -- when b"10011" =>
	            -- for byte_index in 0 to (C_S_AXI_DATA_WIDTH/8-1) loop
	              -- if ( S_AXI_WSTRB(byte_index) = '1' ) then
	                -- -- Respective byte enables are asserted as per write strobes                   
	                -- -- slave registor 19
	                -- slv_reg19_nr_activity(byte_index*8+7 downto byte_index*8) <= S_AXI_WDATA(byte_index*8+7 downto byte_index*8);
	              -- end if;
	            -- end loop;
	          when b"10100" =>
	            for byte_index in 0 to (C_S_AXI_DATA_WIDTH/8-1) loop
	              if ( S_AXI_WSTRB(byte_index) = '1' ) then
	                -- Respective byte enables are asserted as per write strobes                   
	                -- slave registor 20
	                slv_reg20_led(byte_index*8+7 downto byte_index*8) <= S_AXI_WDATA(byte_index*8+7 downto byte_index*8);
	              end if;
	            end loop;
	          when b"10101" =>
	            for byte_index in 0 to (C_S_AXI_DATA_WIDTH/8-1) loop
	              if ( S_AXI_WSTRB(byte_index) = '1' ) then
	                -- Respective byte enables are asserted as per write strobes                   
	                -- slave registor 21
	                slv_reg21_gradient_x(byte_index*8+7 downto byte_index*8) <= S_AXI_WDATA(byte_index*8+7 downto byte_index*8);
	              end if;
	            end loop;
	          when b"10110" =>
	            for byte_index in 0 to (C_S_AXI_DATA_WIDTH/8-1) loop
	              if ( S_AXI_WSTRB(byte_index) = '1' ) then
	                -- Respective byte enables are asserted as per write strobes                   
	                -- slave registor 22
	                slv_reg22_gradient_y(byte_index*8+7 downto byte_index*8) <= S_AXI_WDATA(byte_index*8+7 downto byte_index*8);
	              end if;
	            end loop;
	          when b"10111" =>
	            for byte_index in 0 to (C_S_AXI_DATA_WIDTH/8-1) loop
	              if ( S_AXI_WSTRB(byte_index) = '1' ) then
	                -- Respective byte enables are asserted as per write strobes                   
	                -- slave registor 23
	                slv_reg23_gradient_z(byte_index*8+7 downto byte_index*8) <= S_AXI_WDATA(byte_index*8+7 downto byte_index*8);
	              end if;
	            end loop;
	          when b"11000" =>
	            for byte_index in 0 to (C_S_AXI_DATA_WIDTH/8-1) loop
	              if ( S_AXI_WSTRB(byte_index) = '1' ) then
	                -- Respective byte enables are asserted as per write strobes                   
	                -- slave registor 24
	                slv_reg24_gradient_x_ref(byte_index*8+7 downto byte_index*8) <= S_AXI_WDATA(byte_index*8+7 downto byte_index*8);
	              end if;
	            end loop;
	          when b"11001" =>
	            for byte_index in 0 to (C_S_AXI_DATA_WIDTH/8-1) loop
	              if ( S_AXI_WSTRB(byte_index) = '1' ) then
	                -- Respective byte enables are asserted as per write strobes                   
	                -- slave registor 25
	                slv_reg25_gradient_y_ref(byte_index*8+7 downto byte_index*8) <= S_AXI_WDATA(byte_index*8+7 downto byte_index*8);
	              end if;
	            end loop;
	          when b"11010" =>
	            for byte_index in 0 to (C_S_AXI_DATA_WIDTH/8-1) loop
	              if ( S_AXI_WSTRB(byte_index) = '1' ) then
	                -- Respective byte enables are asserted as per write strobes                   
	                -- slave registor 26
	                slv_reg26_gradient_z_ref(byte_index*8+7 downto byte_index*8) <= S_AXI_WDATA(byte_index*8+7 downto byte_index*8);
	              end if;
	            end loop;
	          when b"11011" =>
	            for byte_index in 0 to (C_S_AXI_DATA_WIDTH/8-1) loop
	              if ( S_AXI_WSTRB(byte_index) = '1' ) then
	                -- Respective byte enables are asserted as per write strobes
	                -- slave register 34: commit staged section into section RAM
	                slv_reg27_commit_section(byte_index*8+7 downto byte_index*8) <= S_AXI_WDATA(byte_index*8+7 downto byte_index*8);
	              end if;
	            end loop;
	            section_commit_pulse <= '1';
	          when b"11100" =>
	            for byte_index in 0 to (C_S_AXI_DATA_WIDTH/8-1) loop
	              if ( S_AXI_WSTRB(byte_index) = '1' ) then
	                -- Respective byte enables are asserted as per write strobes
	                -- slave register 35: section index for readback
	                slv_reg28_readback_section(byte_index*8+7 downto byte_index*8) <= S_AXI_WDATA(byte_index*8+7 downto byte_index*8);
	              end if;
	            end loop;
	          when b"11101" =>
	            for byte_index in 0 to (C_S_AXI_DATA_WIDTH/8-1) loop
	              if ( S_AXI_WSTRB(byte_index) = '1' ) then
	                -- Respective byte enables are asserted as per write strobes
	                -- slave register 36: word index for readback
	                slv_reg29_readback_word(byte_index*8+7 downto byte_index*8) <= S_AXI_WDATA(byte_index*8+7 downto byte_index*8);
	              end if;
	            end loop;
	          when b"11111" =>
	            for byte_index in 0 to (C_S_AXI_DATA_WIDTH/8-1) loop
	              if ( S_AXI_WSTRB(byte_index) = '1' ) then
	                -- Slave register 38: trigger mode for the staged section.
	                slv_reg31_trigger_mode(byte_index*8+7 downto byte_index*8) <= S_AXI_WDATA(byte_index*8+7 downto byte_index*8);
	              end if;
	            end loop;
	          when others =>
	            slv_reg0_sequence_generator_en 	  			<= slv_reg0_sequence_generator_en;
	            slv_reg1_set_nr_sections 			<= slv_reg1_set_nr_sections;
	            slv_reg2_write_sel_section   			  			<= slv_reg2_write_sel_section;
	            slv_reg3_set_section_type    			<= slv_reg3_set_section_type;
	            slv_reg4_set_delay      		<= slv_reg4_set_delay;
	            slv_reg5_set_mux 					<= slv_reg5_set_mux;
	            slv_reg6_set_start_repeat_pointer 			<= slv_reg6_set_start_repeat_pointer;
	            slv_reg7_set_end_repeat_pointer 		<= slv_reg7_set_end_repeat_pointer;
	            slv_reg8_set_cycle_repetition_number 			<= slv_reg8_set_cycle_repetition_number;
	            slv_reg9_set_experiment_repetition_number 		<= slv_reg9_set_experiment_repetition_number;
	            slv_reg10_set_phase_ch0 			<= slv_reg10_set_phase_ch0;
	            slv_reg11_set_frequency_ch0 			<= slv_reg11_set_frequency_ch0;
	            slv_reg12_set_phase_ch1 		<= slv_reg12_set_phase_ch1;
	            slv_reg13_set_frequency_ch1 	<= slv_reg13_set_frequency_ch1;
	            slv_reg14_set_resetn_dds 				<= slv_reg14_set_resetn_dds;
				-- slv_reg15_busy(0) 						<= slv_reg15_busy(0);
	            -- slv_reg16_data_ready(0) 					<= slv_reg16_data_ready(0);
	            -- slv_reg17_nr_dds_ch <= slv_reg17_nr_dds_ch;
	            -- slv_reg18_mem_depth <= slv_reg18_mem_depth;
	            -- slv_reg19_nr_activity <= slv_reg19_nr_activity;
	            slv_reg20_led <= slv_reg20_led;
	            slv_reg21_gradient_x <= slv_reg21_gradient_x;
	            slv_reg22_gradient_y <= slv_reg22_gradient_y;
	            slv_reg23_gradient_z <= slv_reg23_gradient_z;
	            slv_reg24_gradient_x_ref <= slv_reg24_gradient_x_ref;
	            slv_reg25_gradient_y_ref <= slv_reg25_gradient_y_ref;
	            slv_reg26_gradient_z_ref <= slv_reg26_gradient_z_ref;
	            slv_reg27_commit_section <= slv_reg27_commit_section;
	            slv_reg28_readback_section <= slv_reg28_readback_section;
	            slv_reg29_readback_word <= slv_reg29_readback_word;
	            slv_reg31_trigger_mode <= slv_reg31_trigger_mode;
	        end case;
	      end if;
	    end if;
	  end if;                   
	end process; 

	-- Implement write response logic generation
	-- The write response and response valid signals are asserted by the slave 
	-- when axi_wready, S_AXI_WVALID, axi_wready and S_AXI_WVALID are asserted.  
	-- This marks the acceptance of address and indicates the status of 
	-- write transaction.

	process (S_AXI_ACLK)
	begin
	  if rising_edge(S_AXI_ACLK) then 
	    if S_AXI_ARESETN = '0' then
	      axi_bvalid  <= '0';
	      axi_bresp   <= "00"; --need to work more on the responses
	    else
	      if (axi_awready = '1' and S_AXI_AWVALID = '1' and axi_wready = '1' and S_AXI_WVALID = '1' and axi_bvalid = '0'  ) then
	        axi_bvalid <= '1';
	        axi_bresp  <= "00"; 
	      elsif (S_AXI_BREADY = '1' and axi_bvalid = '1') then   --check if bready is asserted while bvalid is high)
	        axi_bvalid <= '0';                                 -- (there is a possibility that bready is always asserted high)
	      end if;
	    end if;
	  end if;                   
	end process; 

	-- Implement axi_arready generation
	-- axi_arready is asserted for one S_AXI_ACLK clock cycle when
	-- S_AXI_ARVALID is asserted. axi_awready is 
	-- de-asserted when reset (active low) is asserted. 
	-- The read address is also latched when S_AXI_ARVALID is 
	-- asserted. axi_araddr is reset to zero on reset assertion.

	process (S_AXI_ACLK)
	begin
	  if rising_edge(S_AXI_ACLK) then 
	    if S_AXI_ARESETN = '0' then
	      axi_arready <= '0';
	      axi_araddr  <= (others => '1');
	    else
	      if (axi_arready = '0' and S_AXI_ARVALID = '1') then
	        -- indicates that the slave has acceped the valid read address
	        axi_arready <= '1';
	        -- Read Address latching 
	        axi_araddr  <= S_AXI_ARADDR;           
	      else
	        axi_arready <= '0';
	      end if;
	    end if;
	  end if;                   
	end process; 

	-- Implement axi_arvalid generation
	-- axi_rvalid is asserted for one S_AXI_ACLK clock cycle when both 
	-- S_AXI_ARVALID and axi_arready are asserted. The slave registers 
	-- data are available on the axi_rdata bus at this instance. The 
	-- assertion of axi_rvalid marks the validity of read data on the 
	-- bus and axi_rresp indicates the status of read transaction.axi_rvalid 
	-- is deasserted on reset (active low). axi_rresp and axi_rdata are 
	-- cleared to zero on reset (active low).  
	process (S_AXI_ACLK)
	begin
	  if rising_edge(S_AXI_ACLK) then
	    if S_AXI_ARESETN = '0' then
	      axi_rvalid <= '0';
	      axi_rresp  <= "00";
	    else
	      if (axi_arready = '1' and S_AXI_ARVALID = '1' and axi_rvalid = '0') then
	        -- Valid read data is available at the read data bus
	        axi_rvalid <= '1';
	        axi_rresp  <= "00"; -- 'OKAY' response
	      elsif (axi_rvalid = '1' and S_AXI_RREADY = '1') then
	        -- Read data is accepted by the master
	        axi_rvalid <= '0';
	      end if;            
	    end if;
	  end if;
	end process;

	-- Implement memory mapped register select and read logic generation
	-- Slave register read enable is asserted when valid address is available
	-- and the slave is ready to accept the read address.
	slv_reg_rden <= axi_arready and S_AXI_ARVALID and (not axi_rvalid) ;

	process (all)
	variable loc_addr :std_logic_vector(OPT_MEM_ADDR_BITS downto 0);
	begin
	    -- Address decoding for reading registers
	    loc_addr := axi_araddr(ADDR_LSB + OPT_MEM_ADDR_BITS downto ADDR_LSB);
	    case loc_addr is
	      when b"00000" =>
	        reg_data_out <= slv_reg0_sequence_generator_en;
	      when b"00001" =>
	        reg_data_out <= slv_reg1_set_nr_sections;
	      when b"00010" =>
	        reg_data_out <= slv_reg2_write_sel_section;
	      when b"00011" =>
	        reg_data_out <= slv_reg3_set_section_type;
	      when b"00100" =>
	        reg_data_out <= slv_reg4_set_delay;
	      when b"00101" =>
	        reg_data_out <= slv_reg5_set_mux;
	      when b"00110" =>
	        reg_data_out <= slv_reg6_set_start_repeat_pointer;
	      when b"00111" =>
	        reg_data_out <= slv_reg7_set_end_repeat_pointer;
	      when b"01000" =>
	        reg_data_out <= slv_reg8_set_cycle_repetition_number;
	      when b"01001" =>
	        reg_data_out <= slv_reg9_set_experiment_repetition_number;
	      when b"01010" =>
	        reg_data_out <= slv_reg10_set_phase_ch0;
	      when b"01011" =>
	        reg_data_out <= slv_reg11_set_frequency_ch0;
	      when b"01100" =>
	        reg_data_out <= slv_reg12_set_phase_ch1;
	      when b"01101" =>
	        reg_data_out <= slv_reg13_set_frequency_ch1;
	      when b"01110" =>
	        reg_data_out <= slv_reg14_set_resetn_dds;
	      when b"01111" =>
	        reg_data_out <= slv_reg15_busy;
	      when b"10000" =>
	        reg_data_out <= slv_reg16_data_ready;
	      when b"10001" =>
	        reg_data_out <= slv_reg17_nr_dds_ch;
	      when b"10010" =>
	        reg_data_out <= slv_reg18_mem_depth;
	      when b"10011" =>
	        reg_data_out <= slv_reg19_nr_activity;
	      when b"10100" =>
	        reg_data_out <= slv_reg20_led;
	      when b"10101" =>
	        reg_data_out <= slv_reg21_gradient_x;
	      when b"10110" =>
	        reg_data_out <= slv_reg22_gradient_y;
	      when b"10111" =>
	        reg_data_out <= slv_reg23_gradient_z;
	      when b"11000" =>
	        reg_data_out <= slv_reg24_gradient_x_ref;
	      when b"11001" =>
	        reg_data_out <= slv_reg25_gradient_y_ref;
	      when b"11010" =>
	        reg_data_out <= slv_reg26_gradient_z_ref;
	      when b"11011" =>
	        reg_data_out <= slv_reg27_commit_section;
	      when b"11100" =>
	        reg_data_out <= slv_reg28_readback_section;
	      when b"11101" =>
	        reg_data_out <= slv_reg29_readback_word;
	      when b"11110" =>
	        reg_data_out <= slv_reg30_readback_data;
	      when b"11111" =>
	        reg_data_out <= slv_reg31_trigger_mode;
	      when others =>
	        reg_data_out  <= (others => '0');
	    end case;
	end process; 

	-- Output register or memory read data
	process( S_AXI_ACLK ) is
	begin
	  if (rising_edge (S_AXI_ACLK)) then
	    if ( S_AXI_ARESETN = '0' ) then
	      axi_rdata  <= (others => '0');
	    else
	      if (slv_reg_rden = '1') then
	        -- When there is a valid read address (S_AXI_ARVALID) with 
	        -- acceptance of read address by the slave (axi_arready), 
	        -- output the read dada 
	        -- Read address mux
	          axi_rdata <= reg_data_out;     -- register read data
	      end if;   
	    end if;
	  end if;
	end process;


	-- Add user logic here
	fpga_pulse_gen_top_inst: ENTITY work.fpga_pulse_gen_top(Behavioral)
	PORT MAP 
	(	
		clk							 		=> S_AXI_ACLK,				 			-- axi clock
		o_tx_pulse					 		=> o_tx_pulse,					-- transmitter activation pulse
		o_rx_pulse					 		=> o_rx_pulse,					-- receiver activation pulse
		o_ext_trigger						=> o_ext_trigger,
		o_modulation_trigger				=> o_modulation_trigger,
		ov_config_dds_data_ch0				=> ov_config_dds_data_ch0,
		o_config_tvalid_ch0					=> o_config_tvalid_ch0,
		ov_config_dds_data_ch1				=> ov_config_dds_data_ch1,
		o_config_tvalid_ch1					=> o_config_tvalid_ch1,
		o_dds_rstn							=> o_dds_rstn,		
		o_mux_ch							=> o_mux_ch,		
		i_en					 	 		=> slv_reg0_sequence_generator_en(0),
		iv_set_nr_sections  				=> unsigned(slv_reg1_set_nr_sections),
		iv_write_sel_section				=> unsigned(slv_reg2_write_sel_section),
		i_section_commit					=> section_commit_pulse,
		iv_set_section_type	 				=> unsigned(slv_reg3_set_section_type),
		iv_set_delay	 					=> unsigned(slv_reg4_set_delay),
		iv_set_mux		 					=> unsigned(slv_reg5_set_mux),
		iv_set_trigger_mode				=> unsigned(slv_reg31_trigger_mode),
		iv_set_start_repeat_pointer  		=> unsigned(slv_reg6_set_start_repeat_pointer),
		iv_set_end_repeat_pointer			=> unsigned(slv_reg7_set_end_repeat_pointer),
		iv_set_cycle_repetition_number		=> unsigned(slv_reg8_set_cycle_repetition_number),
		iv_set_experiment_repetition_number => unsigned(slv_reg9_set_experiment_repetition_number),
		iv_set_phase_ch0					=> unsigned(slv_reg10_set_phase_ch0),
		iv_set_frequency_ch0 				=> unsigned(slv_reg11_set_frequency_ch0),
		iv_set_phase_ch1					=> unsigned(slv_reg12_set_phase_ch1),
		iv_set_frequency_ch1				=> unsigned(slv_reg13_set_frequency_ch1),
		iv_set_resetn_dds		 			=> unsigned(slv_reg14_set_resetn_dds), 		-- selects the dds channel to config	
		iv_set_gradient_x					=> unsigned(slv_reg21_gradient_x),
		iv_set_gradient_y					=> unsigned(slv_reg22_gradient_y),
		iv_set_gradient_z					=> unsigned(slv_reg23_gradient_z),
		iv_set_gradient_x_ref				=> unsigned(slv_reg24_gradient_x_ref),
		iv_set_gradient_y_ref				=> unsigned(slv_reg25_gradient_y_ref),
		iv_set_gradient_z_ref				=> unsigned(slv_reg26_gradient_z_ref),		
		o_busy			 					=> slv_reg15_busy(0), 						-- configuration the phase of dds
		o_data_ready		 				=> slv_reg16_data_ready(0),					-- configuraton the frequency of dds
		ov_nr_dds_ch						=> slv_reg17_nr_dds_ch,		
		ov_mem_depth				 		=> slv_reg18_mem_depth,				
		ov_nr_activity				 		=> slv_reg19_nr_activity,		-- get the number of the dds
		ov_set_gradient_x					=> gradient_x,
		ov_set_gradient_y					=> gradient_y,
		ov_set_gradient_z					=> gradient_z,
		ov_set_gradient_x_ref				=> gradient_x_ref,
		ov_set_gradient_y_ref				=> gradient_y_ref,
		ov_set_gradient_z_ref				=> gradient_z_ref,
		o_gradient_tvalid					=> o_gradient_tvalid,		
		iv_readback_sel_section				=> unsigned(slv_reg28_readback_section),
		iv_readback_word_index				=> unsigned(slv_reg29_readback_word),
		ov_readback_word_data				=> slv_reg30_readback_data
		
	);
		o_pulse_gen_led		<= slv_reg20_led(0);
		ov_gradient_x		<= gradient_x(C_GRADIENT_DAC_WIDTH - 1 DOWNTO 0);
		ov_gradient_y		<= gradient_y(C_GRADIENT_DAC_WIDTH - 1 DOWNTO 0);
		ov_gradient_z		<= gradient_z(C_GRADIENT_DAC_WIDTH - 1 DOWNTO 0);
		ov_gradient_x_ref	<= gradient_x_ref(C_GRADIENT_DAC_WIDTH - 1 DOWNTO 0);
		ov_gradient_y_ref	<= gradient_y_ref(C_GRADIENT_DAC_WIDTH - 1 DOWNTO 0);
		ov_gradient_z_ref	<= gradient_z_ref(C_GRADIENT_DAC_WIDTH - 1 DOWNTO 0);		
	-- User logic ends
end arch_imp;
