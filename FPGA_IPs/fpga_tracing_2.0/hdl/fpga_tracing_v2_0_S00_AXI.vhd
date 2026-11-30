library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;

USE work.fpga_tracing_pkg.ALL;

entity fpga_tracing_v2_0_S00_AXI is
	generic (
		-- Users to add parameters here

		-- User parameters ends
		-- Do not modify the parameters beyond this line

		-- Width of S_AXI data bus
		C_S_AXI_DATA_WIDTH	: integer	:= 32;
		-- Width of S_AXI address bus
		C_S_AXI_ADDR_WIDTH	: integer	:= 10
	);
	port (
		-- Users to add ports here
		o_led					: out std_logic;
       
	    iv_analog_data          : in  t_tracing_analog_data_signals(C_NR_ANALOG_CHAN - 1 DOWNTO 0);  -- analog input data
        iv_binary_ch            : in  std_logic_vector(C_NR_DIGITAL_CHAN - 1 DOWNTO 0);  -- binary signals
		
		o_start_stream			: out std_logic; -- start stream
		o_sample_clk			: out std_logic; -- write memory enable pulse one clock
		ov_sample_stream 		: out t_tracing_analog_data_signals(C_NR_ANALOG_CHAN - 1 downto 0); -- analog data
		ov_nr_rx_pulse			: out std_logic_vector(C_S_AXI_DATA_WIDTH - 1 downto 0); -- config number of the rx pulse
		i_auto_trigger 			: in std_logic; -- stream control auto trigger signal
		o_busy					: out std_logic;
		ov_nr_sample			: out std_logic_vector(C_S_AXI_DATA_WIDTH - 1 downto 0); -- set the number of sample
		o_trigger				: out std_logic;
		o_type_stream			: out std_logic;
		iv_rest_samples			: in std_logic_vector(C_S_AXI_DATA_WIDTH - 1 downto 0);
		i_stream_busy			: in std_logic;			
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
end fpga_tracing_v2_0_S00_AXI;

architecture arch_imp of fpga_tracing_v2_0_S00_AXI is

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
	constant OPT_MEM_ADDR_BITS : integer := 7;
	------------------------------------------------
	---- Signals for user logic register space example
	--------------------------------------------------
	---- Number of Slave Registers 256
	
	signal slv_reg0_en								:std_logic_vector(C_S_AXI_DATA_WIDTH-1 downto 0);
	signal slv_reg1_single_shot_toggle				:std_logic_vector(C_S_AXI_DATA_WIDTH-1 downto 0);
	signal slv_reg2_sel_analog_trig_ch				:std_logic_vector(C_S_AXI_DATA_WIDTH-1 downto 0);
	signal slv_reg3_analog_trig_ris_en				:std_logic_vector(C_S_AXI_DATA_WIDTH-1 downto 0);
	signal slv_reg4_analog_trig_fal_en				:std_logic_vector(C_S_AXI_DATA_WIDTH-1 downto 0);
	signal slv_reg5_binary_ch_ris_trig_en			:std_logic_vector(C_S_AXI_DATA_WIDTH-1 downto 0);
	signal slv_reg6_binary_ch_fal_trig_en			:std_logic_vector(C_S_AXI_DATA_WIDTH-1 downto 0);
	signal slv_reg7_arm								:std_logic_vector(C_S_AXI_DATA_WIDTH-1 downto 0);
	signal slv_reg8_nr_of_samples					:std_logic_vector(C_S_AXI_DATA_WIDTH-1 downto 0);
	signal slv_reg9_step							:std_logic_vector(C_S_AXI_DATA_WIDTH-1 downto 0);
	signal slv_reg10_delay							:std_logic_vector(C_S_AXI_DATA_WIDTH-1 downto 0);
	signal slv_reg11_read_memory					:std_logic_vector(C_S_AXI_DATA_WIDTH-1 downto 0);
	signal slv_reg12_rd_addr						:std_logic_vector(C_S_AXI_DATA_WIDTH-1 downto 0);
	signal slv_reg13_sample_to_send					:std_logic_vector(C_S_AXI_DATA_WIDTH-1 downto 0);
	signal slv_reg14_nr_analog_channels				:std_logic_vector(C_S_AXI_DATA_WIDTH-1 downto 0);
	signal slv_reg15_nr_digital_channels			:std_logic_vector(C_S_AXI_DATA_WIDTH-1 downto 0);
	signal slv_reg16_nr_analog_memories				:std_logic_vector(C_S_AXI_DATA_WIDTH-1 downto 0);
	signal slv_reg17_nr_digital_memories			:std_logic_vector(C_S_AXI_DATA_WIDTH-1 downto 0);
	signal slv_reg18_memory_depth					:std_logic_vector(C_S_AXI_DATA_WIDTH-1 downto 0);
	signal slv_reg19_busy							:std_logic_vector(C_S_AXI_DATA_WIDTH-1 downto 0);
	signal slv_reg20_data_ready						:std_logic_vector(C_S_AXI_DATA_WIDTH-1 downto 0);
	signal slv_reg21_led							:std_logic_vector(C_S_AXI_DATA_WIDTH-1 downto 0);
	signal slv_reg22_analog_trig_level			    :std_logic_vector(C_S_AXI_DATA_WIDTH-1 downto 0);
	signal slv_reg23_ctrl_mux_select_analog_memory  :std_logic_vector(C_S_AXI_DATA_WIDTH-1 downto 0);
	signal slv_reg24_ctrl_mux_selected_analog_ch	:std_logic_vector(C_S_AXI_DATA_WIDTH-1 downto 0);
	signal slv_reg25_nr_rx_pulse					:std_logic_vector(C_S_AXI_DATA_WIDTH-1 downto 0);
	signal slv_reg26_start_stream					:std_logic_vector(C_S_AXI_DATA_WIDTH-1 downto 0);	
	signal slv_reg27_type_stream					:std_logic_vector(C_S_AXI_DATA_WIDTH-1 downto 0);
	signal slv_reg28_rest_samples					:std_logic_vector(C_S_AXI_DATA_WIDTH-1 downto 0);	
	signal slv_reg29_stream_busy					:std_logic_vector(C_S_AXI_DATA_WIDTH-1 downto 0);
	
	signal slv_reg_rden	: std_logic;
	signal slv_reg_wren	: std_logic;
	signal reg_data_out	:std_logic_vector(C_S_AXI_DATA_WIDTH-1 downto 0);
	signal byte_index	: integer;
	signal aw_en	: std_logic;

-- tracing control signal
	signal 
		en,
		single_shot_toggle,
		analog_trig_ris_en,
		analog_trig_fal_en,
		arm,
		busy,
		data_ready,
		auto_arm,
		auto_single_shot,
		auto_arm_i,
		auto_single_shot_i
		: std_logic := '0';			
    signal
        sel_analog_trig_ch
        : unsigned(C_SEL_ANALOG_CH_WIDTH - 1 DOWNTO 0) := (OTHERS => '0');
    signal
        analog_trigger_level
        : t_tracing_analog_data(C_DATA_WIDTH - 1 DOWNTO 0) := (OTHERS => '0');
    signal
        ctrl_analog_mux
        : t_tracing_ctrl_data(C_NR_ANALOG_MEMORIES - 1 DOWNTO 0) := (OTHERS => (OTHERS => '0'));
    signal
        binary_ch_ris_trig_en,
        binary_ch_fal_trig_en
        : std_logic_vector(C_NR_DIGITAL_CHAN - 1 DOWNTO 0) := (OTHERS => '0');
    signal
        nr_of_samples
        : unsigned(C_MEM_ADDR_WIDTH DOWNTO 0) := (OTHERS => '0');
    signal
        step,
        nr_analog_channels,
        nr_digital_channels,
        nr_analog_memories,
        nr_digital_memories,
        memory_depth
        : unsigned(C_DATA_WIDTH - 1 DOWNTO 0) := (OTHERS => '0');
    signal
        delay
        : signed(C_DATA_WIDTH - 1 DOWNTO 0) := (OTHERS => '0');
    signal
        read_memory
        : unsigned(C_SELECT_MEMORY_WIDTH - 1 DOWNTO 0) := (OTHERS => '0');
    signal
        rd_addr
        : unsigned(C_MEM_ADDR_WIDTH - 1 DOWNTO 0) := (OTHERS => '0');
    signal
        sample_to_send
        : std_logic_vector(C_DATA_WIDTH - 1 DOWNTO 0) := (OTHERS => '0');
    signal
        ctrl_mux_selected_analog_ch
        : unsigned(C_SEL_ANALOG_CH_WIDTH - 1 DOWNTO 0) := (OTHERS => '0');
	
	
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
		slv_reg1_single_shot_toggle 				<= (others => '0');
	    slv_reg7_arm								<= (others => '0');
		slv_reg26_start_stream						<= (others => '0');		
	    if S_AXI_ARESETN = '0' then
	      slv_reg0_en 								<= (others => '0'); -- configuration address begin
	      slv_reg1_single_shot_toggle 				<= (others => '0');
	      slv_reg2_sel_analog_trig_ch 				<= (others => '0');
	      slv_reg3_analog_trig_ris_en 				<= (others => '0');
	      slv_reg4_analog_trig_fal_en 				<= (others => '0');
	      slv_reg5_binary_ch_ris_trig_en			<= (others => '0');
	      slv_reg6_binary_ch_fal_trig_en 			<= (others => '0');
	      slv_reg7_arm								<= (others => '0');
	      slv_reg8_nr_of_samples 					<= (others => '0');
	      slv_reg9_step 							<= (others => '0');
	      slv_reg10_delay 							<= (others => '0');
	      slv_reg11_read_memory 					<= (others => '0');
	      slv_reg12_rd_addr 						<= (others => '0');
--	      slv_reg13_sample_to_send 					<= (others => '0'); -- read the data from register address
--	      slv_reg14_nr_analog_channels	 			<= (others => '0');
--	      slv_reg15_nr_digital_channels 			<= (others => '0');
--	      slv_reg16_nr_analog_memories 				<= (others => '0');
--	      slv_reg17_nr_digital_memories 			<= (others => '0');
--	      slv_reg18_memory_depth 					<= (others => '0');
--	      slv_reg19_busy 							<= (others => '0');
--	      slv_reg20_data_ready 						<= (others => '0');
	      slv_reg21_led 							<= (others => '0'); -- status output for test
	      slv_reg22_analog_trig_level 				<= (others => '0');
	      slv_reg23_ctrl_mux_select_analog_memory 	<= (others => '0'); -- memories faced address begin
	      slv_reg24_ctrl_mux_selected_analog_ch 	<= (others => '0');
		  ctrl_analog_mux 							<= (others=>(others => '0'));
		  slv_reg25_nr_rx_pulse 					<= (others => '0');
	      slv_reg26_start_stream 					<= (others => '0');
	      slv_reg27_type_stream 					<= (others => '0');
	    else
	      loc_addr := axi_awaddr(ADDR_LSB + OPT_MEM_ADDR_BITS downto ADDR_LSB);
	      if (slv_reg_wren = '1') then
	        case loc_addr is
	          when b"00000000" =>
	            for byte_index in 0 to (C_S_AXI_DATA_WIDTH/8-1) loop
	              if ( S_AXI_WSTRB(byte_index) = '1' ) then
	                -- Respective byte enables are asserted as per write strobes                   
	                -- slave registor 0
	                slv_reg0_en(byte_index*8+7 downto byte_index*8) <= S_AXI_WDATA(byte_index*8+7 downto byte_index*8);
	              end if;
	            end loop;
	          when b"00000001" =>
	            for byte_index in 0 to (C_S_AXI_DATA_WIDTH/8-1) loop
	              if ( S_AXI_WSTRB(byte_index) = '1' ) then
	                -- Respective byte enables are asserted as per write strobes                   
	                -- slave registor 1
	                slv_reg1_single_shot_toggle(byte_index*8+7 downto byte_index*8) <= S_AXI_WDATA(byte_index*8+7 downto byte_index*8);
	              end if;
	            end loop;
	          when b"00000010" =>
	            for byte_index in 0 to (C_S_AXI_DATA_WIDTH/8-1) loop
	              if ( S_AXI_WSTRB(byte_index) = '1' ) then
	                -- Respective byte enables are asserted as per write strobes                   
	                -- slave registor 2
	                slv_reg2_sel_analog_trig_ch(byte_index*8+7 downto byte_index*8) <= S_AXI_WDATA(byte_index*8+7 downto byte_index*8);
	              end if;
	            end loop;
	          when b"00000011" =>
	            for byte_index in 0 to (C_S_AXI_DATA_WIDTH/8-1) loop
	              if ( S_AXI_WSTRB(byte_index) = '1' ) then
	                -- Respective byte enables are asserted as per write strobes                   
	                -- slave registor 3
	                slv_reg3_analog_trig_ris_en(byte_index*8+7 downto byte_index*8) <= S_AXI_WDATA(byte_index*8+7 downto byte_index*8);
	              end if;
	            end loop;
	          when b"00000100" =>
	            for byte_index in 0 to (C_S_AXI_DATA_WIDTH/8-1) loop
	              if ( S_AXI_WSTRB(byte_index) = '1' ) then
	                -- Respective byte enables are asserted as per write strobes                   
	                -- slave registor 4
	                slv_reg4_analog_trig_fal_en(byte_index*8+7 downto byte_index*8) <= S_AXI_WDATA(byte_index*8+7 downto byte_index*8);
	              end if;
	            end loop;
	          when b"00000101" =>
	            for byte_index in 0 to (C_S_AXI_DATA_WIDTH/8-1) loop
	              if ( S_AXI_WSTRB(byte_index) = '1' ) then
	                -- Respective byte enables are asserted as per write strobes                   
	                -- slave registor 5
	                slv_reg5_binary_ch_ris_trig_en(byte_index*8+7 downto byte_index*8) <= S_AXI_WDATA(byte_index*8+7 downto byte_index*8);
	              end if;
	            end loop;
	          when b"00000110" =>
	            for byte_index in 0 to (C_S_AXI_DATA_WIDTH/8-1) loop
	              if ( S_AXI_WSTRB(byte_index) = '1' ) then
	                -- Respective byte enables are asserted as per write strobes                   
	                -- slave registor 6
	                slv_reg6_binary_ch_fal_trig_en(byte_index*8+7 downto byte_index*8) <= S_AXI_WDATA(byte_index*8+7 downto byte_index*8);
	              end if;
	            end loop;
	          when b"00000111" =>
	            for byte_index in 0 to (C_S_AXI_DATA_WIDTH/8-1) loop
	              if ( S_AXI_WSTRB(byte_index) = '1' ) then
	                -- Respective byte enables are asserted as per write strobes                   
	                -- slave registor 7
	                slv_reg7_arm(byte_index*8+7 downto byte_index*8) <= S_AXI_WDATA(byte_index*8+7 downto byte_index*8);
	              end if;
	            end loop;
	          when b"00001000" =>
	            for byte_index in 0 to (C_S_AXI_DATA_WIDTH/8-1) loop
	              if ( S_AXI_WSTRB(byte_index) = '1' ) then
	                -- Respective byte enables are asserted as per write strobes                   
	                -- slave registor 8
	                slv_reg8_nr_of_samples(byte_index*8+7 downto byte_index*8) <= S_AXI_WDATA(byte_index*8+7 downto byte_index*8);
	              end if;
	            end loop;
	          when b"00001001" =>
	            for byte_index in 0 to (C_S_AXI_DATA_WIDTH/8-1) loop
	              if ( S_AXI_WSTRB(byte_index) = '1' ) then
	                -- Respective byte enables are asserted as per write strobes                   
	                -- slave registor 9
	                slv_reg9_step(byte_index*8+7 downto byte_index*8) <= S_AXI_WDATA(byte_index*8+7 downto byte_index*8);
	              end if;
	            end loop;
	          when b"00001010" =>
	            for byte_index in 0 to (C_S_AXI_DATA_WIDTH/8-1) loop
	              if ( S_AXI_WSTRB(byte_index) = '1' ) then
	                -- Respective byte enables are asserted as per write strobes                   
	                -- slave registor 10
	                slv_reg10_delay(byte_index*8+7 downto byte_index*8) <= S_AXI_WDATA(byte_index*8+7 downto byte_index*8);
	              end if;
	            end loop;
	          when b"00001011" =>
	            for byte_index in 0 to (C_S_AXI_DATA_WIDTH/8-1) loop
	              if ( S_AXI_WSTRB(byte_index) = '1' ) then
	                -- Respective byte enables are asserted as per write strobes                   
	                -- slave registor 11
	                slv_reg11_read_memory(byte_index*8+7 downto byte_index*8) <= S_AXI_WDATA(byte_index*8+7 downto byte_index*8);
	              end if;
	            end loop;
	          when b"00001100" =>
					for byte_index in 0 to (C_S_AXI_DATA_WIDTH/8-1) loop
					  if ( S_AXI_WSTRB(byte_index) = '1' ) then
						-- Respective byte enables are asserted as per write strobes                   
						-- slave registor 12
						slv_reg12_rd_addr(byte_index*8+7 downto byte_index*8) <= S_AXI_WDATA(byte_index*8+7 downto byte_index*8);
					  end if;
					end loop;
--	           when b"00001101" =>
--	             for byte_index in 0 to (C_S_AXI_DATA_WIDTH/8-1) loop
--	               if ( S_AXI_WSTRB(byte_index) = '1' ) then
--	                 -- Respective byte enables are asserted as per write strobes                   
--	                 -- slave registor 13
--	                 slv_reg13_sample_to_send(byte_index*8+7 downto byte_index*8) <= S_AXI_WDATA(byte_index*8+7 downto byte_index*8);
--	               end if;
--	             end loop;
--	           when b"00001110" =>
--	             for byte_index in 0 to (C_S_AXI_DATA_WIDTH/8-1) loop
--	               if ( S_AXI_WSTRB(byte_index) = '1' ) then
--	                 -- Respective byte enables are asserted as per write strobes                   
--	                 -- slave registor 14
--	                 slv_reg14_nr_analog_channels	(byte_index*8+7 downto byte_index*8) <= S_AXI_WDATA(byte_index*8+7 downto byte_index*8);
--	               end if;
--	             end loop;
--	           when b"00001111" =>
--	             for byte_index in 0 to (C_S_AXI_DATA_WIDTH/8-1) loop
--	               if ( S_AXI_WSTRB(byte_index) = '1' ) then
--	                 -- Respective byte enables are asserted as per write strobes                   
--	                 -- slave registor 15
--	                 slv_reg15_nr_digital_channels(byte_index*8+7 downto byte_index*8) <= S_AXI_WDATA(byte_index*8+7 downto byte_index*8);
--	               end if;
--	             end loop;
--	           when b"00010000" =>
--	             for byte_index in 0 to (C_S_AXI_DATA_WIDTH/8-1) loop
--	               if ( S_AXI_WSTRB(byte_index) = '1' ) then
--	                 -- Respective byte enables are asserted as per write strobes                   
--	                 -- slave registor 16
--	                 slv_reg16_nr_analog_memories(byte_index*8+7 downto byte_index*8) <= S_AXI_WDATA(byte_index*8+7 downto byte_index*8);
--	               end if;
--	             end loop;
--	           when b"00010001" =>
--	             for byte_index in 0 to (C_S_AXI_DATA_WIDTH/8-1) loop
--	               if ( S_AXI_WSTRB(byte_index) = '1' ) then
--	                 -- Respective byte enables are asserted as per write strobes                   
--	                 -- slave registor 17
--	                 slv_reg17_nr_digital_memories(byte_index*8+7 downto byte_index*8) <= S_AXI_WDATA(byte_index*8+7 downto byte_index*8);
--	               end if;
--	             end loop;
--	           when b"00010010" =>
--	             for byte_index in 0 to (C_S_AXI_DATA_WIDTH/8-1) loop
--	               if ( S_AXI_WSTRB(byte_index) = '1' ) then
--	                 -- Respective byte enables are asserted as per write strobes                   
--	                 -- slave registor 18
--	                 slv_reg18_memory_depth(byte_index*8+7 downto byte_index*8) <= S_AXI_WDATA(byte_index*8+7 downto byte_index*8);
--	               end if;
--	             end loop;
--	           when b"00010011" =>
--	             for byte_index in 0 to (C_S_AXI_DATA_WIDTH/8-1) loop
--	               if ( S_AXI_WSTRB(byte_index) = '1' ) then
--	                 -- Respective byte enables are asserted as per write strobes                   
--	                 -- slave registor 19
--	                 slv_reg19_busy(byte_index*8+7 downto byte_index*8) <= S_AXI_WDATA(byte_index*8+7 downto byte_index*8);
--	               end if;
--	             end loop;
--	           when b"00010100" =>
--	             for byte_index in 0 to (C_S_AXI_DATA_WIDTH/8-1) loop
--	               if ( S_AXI_WSTRB(byte_index) = '1' ) then
--	                 -- Respective byte enables are asserted as per write strobes                   
--	                 -- slave registor 20
--	                 slv_reg20_data_ready(byte_index*8+7 downto byte_index*8) <= S_AXI_WDATA(byte_index*8+7 downto byte_index*8);
--	               end if;
--	             end loop;
	          when b"00010101" =>
	            for byte_index in 0 to (C_S_AXI_DATA_WIDTH/8-1) loop
	              if ( S_AXI_WSTRB(byte_index) = '1' ) then
	                -- Respective byte enables are asserted as per write strobes                   
	                -- slave registor 21
	                slv_reg21_led(byte_index*8+7 downto byte_index*8) <= S_AXI_WDATA(byte_index*8+7 downto byte_index*8);
	              end if;
	            end loop;
	          when b"00010110" =>
	            for byte_index in 0 to (C_S_AXI_DATA_WIDTH/8-1) loop
	              if ( S_AXI_WSTRB(byte_index) = '1' ) then
	                -- Respective byte enables are asserted as per write strobes                   
	                -- slave registor 22
	                slv_reg22_analog_trig_level(byte_index*8+7 downto byte_index*8) <= S_AXI_WDATA(byte_index*8+7 downto byte_index*8);
	              end if;
	            end loop;		  
			  when b"00010111" =>
	            for byte_index in 0 to (C_S_AXI_DATA_WIDTH/8-1) loop
	              if ( S_AXI_WSTRB(byte_index) = '1' ) then
	                -- Respective byte enables are asserted as per write strobes                   
	                -- slave registor 23
	                slv_reg23_ctrl_mux_select_analog_memory(byte_index*8+7 downto byte_index*8) <= S_AXI_WDATA(byte_index*8+7 downto byte_index*8);
	              end if;
	            end loop;			
				ctrl_analog_mux(to_integer(unsigned(S_AXI_WDATA(ctrl_analog_mux'length - 1 downto 0)))) <= unsigned(slv_reg24_ctrl_mux_selected_analog_ch(C_SEL_ANALOG_CH_WIDTH - 1 DOWNTO 0));
	          when b"00011000" =>
	            for byte_index in 0 to (C_S_AXI_DATA_WIDTH/8-1) loop
	              if ( S_AXI_WSTRB(byte_index) = '1' ) then
	                -- Respective byte enables are asserted as per write strobes                   
	                -- slave registor 24
	                slv_reg24_ctrl_mux_selected_analog_ch(byte_index*8+7 downto byte_index*8) <= S_AXI_WDATA(byte_index*8+7 downto byte_index*8);
	              end if;
	            end loop;	 		  			  
			  when b"00011001" =>
	            for byte_index in 0 to (C_S_AXI_DATA_WIDTH/8-1) loop
	              if ( S_AXI_WSTRB(byte_index) = '1' ) then
	                -- Respective byte enables are asserted as per write strobes                   
	                -- slave registor 25
	                slv_reg25_nr_rx_pulse(byte_index*8+7 downto byte_index*8) <= S_AXI_WDATA(byte_index*8+7 downto byte_index*8);
	              end if;
	            end loop;
				
	          when b"00011010" =>
	            for byte_index in 0 to (C_S_AXI_DATA_WIDTH/8-1) loop
	              if ( S_AXI_WSTRB(byte_index) = '1' ) then
	                -- Respective byte enables are asserted as per write strobes                   
	                -- slave registor 26
	                slv_reg26_start_stream(byte_index*8+7 downto byte_index*8) <= S_AXI_WDATA(byte_index*8+7 downto byte_index*8);
	              end if;
	            end loop;
	          when b"00011011" =>
	            for byte_index in 0 to (C_S_AXI_DATA_WIDTH/8-1) loop
	              if ( S_AXI_WSTRB(byte_index) = '1' ) then
	                -- Respective byte enables are asserted as per write strobes                   
	                -- slave registor 27
	                slv_reg27_type_stream(byte_index*8+7 downto byte_index*8) <= S_AXI_WDATA(byte_index*8+7 downto byte_index*8);
	              end if;
	            end loop;				
	          when others =>
			  
	            slv_reg0_en 							<= slv_reg0_en;
	            slv_reg1_single_shot_toggle 			<= slv_reg1_single_shot_toggle;
	            slv_reg2_sel_analog_trig_ch 			<= slv_reg2_sel_analog_trig_ch;
	            slv_reg3_analog_trig_ris_en 			<= slv_reg3_analog_trig_ris_en;
	            slv_reg4_analog_trig_fal_en 			<= slv_reg4_analog_trig_fal_en;
	            slv_reg5_binary_ch_ris_trig_en 			<= slv_reg5_binary_ch_ris_trig_en;
	            slv_reg6_binary_ch_fal_trig_en 			<= slv_reg6_binary_ch_fal_trig_en;
	            slv_reg7_arm 							<= slv_reg7_arm;
	            slv_reg8_nr_of_samples 					<= slv_reg8_nr_of_samples;
	            slv_reg9_step 							<= slv_reg9_step;
	            slv_reg10_delay 						<= slv_reg10_delay;
	            slv_reg11_read_memory 					<= slv_reg11_read_memory;
	            slv_reg12_rd_addr 						<= slv_reg12_rd_addr;
	            slv_reg13_sample_to_send 				<= slv_reg13_sample_to_send;
	            slv_reg14_nr_analog_channels			<= slv_reg14_nr_analog_channels	;
	            slv_reg15_nr_digital_channels 			<= slv_reg15_nr_digital_channels;
	            slv_reg16_nr_analog_memories 			<= slv_reg16_nr_analog_memories;
	            slv_reg17_nr_digital_memories 			<= slv_reg17_nr_digital_memories;
	            slv_reg18_memory_depth 					<= slv_reg18_memory_depth;
	            slv_reg19_busy 							<= slv_reg19_busy;
	            slv_reg20_data_ready 					<= slv_reg20_data_ready;
	            slv_reg21_led 							<= slv_reg21_led;
	            slv_reg22_analog_trig_level 			<= slv_reg22_analog_trig_level;
	            slv_reg23_ctrl_mux_select_analog_memory <= slv_reg23_ctrl_mux_select_analog_memory;
	            slv_reg24_ctrl_mux_selected_analog_ch 	<= slv_reg24_ctrl_mux_selected_analog_ch;
				ctrl_analog_mux 						<= ctrl_analog_mux; 
	            slv_reg25_nr_rx_pulse 					<= slv_reg25_nr_rx_pulse;
	            slv_reg26_start_stream 					<= slv_reg26_start_stream;	
	            slv_reg27_type_stream 					<= slv_reg27_type_stream;
				slv_reg28_rest_samples 					<= slv_reg28_rest_samples;	
	            slv_reg29_stream_busy 					<= slv_reg29_stream_busy;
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
	slv_reg_rden <= axi_arready and S_AXI_ARVALID and (not axi_rvalid);

	process (slv_reg0_en, slv_reg1_single_shot_toggle, slv_reg2_sel_analog_trig_ch, slv_reg3_analog_trig_ris_en, slv_reg4_analog_trig_fal_en, slv_reg5_binary_ch_ris_trig_en, slv_reg6_binary_ch_fal_trig_en, slv_reg7_arm, slv_reg8_nr_of_samples, slv_reg9_step, slv_reg10_delay, slv_reg11_read_memory, slv_reg12_rd_addr, slv_reg13_sample_to_send, slv_reg14_nr_analog_channels, slv_reg15_nr_digital_channels, slv_reg16_nr_analog_memories, slv_reg17_nr_digital_memories, slv_reg18_memory_depth, slv_reg19_busy, slv_reg20_data_ready, slv_reg21_led, slv_reg22_analog_trig_level, slv_reg23_ctrl_mux_select_analog_memory, slv_reg24_ctrl_mux_selected_analog_ch, slv_reg25_nr_rx_pulse, slv_reg26_start_stream, slv_reg27_type_stream,slv_reg28_rest_samples,slv_reg29_stream_busy,axi_araddr, S_AXI_ARESETN, slv_reg_rden )
	variable loc_addr :std_logic_vector(OPT_MEM_ADDR_BITS downto 0);
	begin
	    -- Address decoding for reading registers
	    loc_addr := axi_araddr(ADDR_LSB + OPT_MEM_ADDR_BITS downto ADDR_LSB);
	    case loc_addr is
	      when b"00000000" =>
	        reg_data_out <= slv_reg0_en;
	      when b"00000001" =>
	        reg_data_out <= slv_reg1_single_shot_toggle;
	      when b"00000010" =>
	        reg_data_out <= slv_reg2_sel_analog_trig_ch;
	      when b"00000011" =>
	        reg_data_out <= slv_reg3_analog_trig_ris_en;
	      when b"00000100" =>
	        reg_data_out <= slv_reg4_analog_trig_fal_en;
	      when b"00000101" =>
	        reg_data_out <= slv_reg5_binary_ch_ris_trig_en;
	      when b"00000110" =>
	        reg_data_out <= slv_reg6_binary_ch_fal_trig_en;
	      when b"00000111" =>
	        reg_data_out <= slv_reg7_arm;
	      when b"00001000" =>
	        reg_data_out <= slv_reg8_nr_of_samples;
	      when b"00001001" =>
	        reg_data_out <= slv_reg9_step;
	      when b"00001010" =>
	        reg_data_out <= slv_reg10_delay;
	      when b"00001011" =>
	        reg_data_out <= slv_reg11_read_memory;
	      when b"00001100" =>
	        reg_data_out <= slv_reg12_rd_addr;
	      when b"00001101" =>
	        reg_data_out <= slv_reg13_sample_to_send;
	      when b"00001110" =>
	        reg_data_out <= slv_reg14_nr_analog_channels;
	      when b"00001111" =>
	        reg_data_out <= slv_reg15_nr_digital_channels;
	      when b"00010000" =>
	        reg_data_out <= slv_reg16_nr_analog_memories;
	      when b"00010001" =>
	        reg_data_out <= slv_reg17_nr_digital_memories;
	      when b"00010010" =>
	        reg_data_out <= slv_reg18_memory_depth;
	      when b"00010011" =>
	        reg_data_out <= slv_reg19_busy;
	      when b"00010100" =>
	        reg_data_out <= slv_reg20_data_ready;
	      when b"00010101" =>
	        reg_data_out <= slv_reg21_led;
	      when b"00010110" =>
	        reg_data_out <= slv_reg22_analog_trig_level;
	      when b"00010111" =>
	        reg_data_out <= slv_reg23_ctrl_mux_select_analog_memory;
	      when b"00011000" =>
	        reg_data_out <= slv_reg24_ctrl_mux_selected_analog_ch;
	      when b"00011001" =>
	        reg_data_out <= slv_reg25_nr_rx_pulse;
	      when b"00011010" =>
	        reg_data_out <= slv_reg26_start_stream;
	      when b"00011011" =>
	        reg_data_out <= slv_reg27_type_stream;
	      when b"00011100" =>
	        reg_data_out <= slv_reg28_rest_samples;
	      when b"00011101" =>
	        reg_data_out <= slv_reg29_stream_busy;			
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
    
	fpga_tracing_top_inst : ENTITY work.fpga_tracing_top(rtl)
        PORT MAP (
            clk        	  				=> S_AXI_ACLK,
            iv_analog_data        		=> iv_analog_data, -- analog input data
		    iv_binary_ch             	=> iv_binary_ch, -- binary signals     	
            i_en          				=> slv_reg0_en(0),
            i_single_shot 				=> auto_single_shot_i,     
		    iv_sel_analog_trig_ch 		=> unsigned(slv_reg2_sel_analog_trig_ch(C_SEL_ANALOG_CH_WIDTH - 1 DOWNTO 0)), -- selects the analog trigger channel 
			i_analog_trig_ris_en  		=> slv_reg3_analog_trig_ris_en(0), -- trigger gets fired if input data gets greater than threshold
            i_analog_trig_fal_en  		=> slv_reg4_analog_trig_fal_en(0), -- trigger gets fired if input data falls below threshold
            iv_binary_ch_ris_trig_en 	=> slv_reg5_binary_ch_ris_trig_en(C_NR_DIGITAL_CHAN - 1 DOWNTO 0), -- enables high transition trigger for selected binary signals     			
            iv_binary_ch_fal_trig_en 	=> slv_reg6_binary_ch_fal_trig_en(C_NR_DIGITAL_CHAN - 1 DOWNTO 0), -- enables low transition trigger for selected binary signals
			i_arm            			=> auto_arm_i, -- if armed system will capture data if trigger if fired			
            iv_nr_of_samples 			=> unsigned(slv_reg8_nr_of_samples(C_MEM_ADDR_WIDTH DOWNTO 0)), -- number of samples to capture
			iv_step          			=> unsigned(slv_reg9_step(C_DATA_WIDTH - 1 DOWNTO 0)), -- controls the sample period
            iv_delay 					=> signed(slv_reg10_delay(C_DATA_WIDTH - 1 DOWNTO 0)), -- controls the sample windows in regards to the trigger 	
			iv_select_memory			=> unsigned(slv_reg11_read_memory(C_SELECT_MEMORY_WIDTH - 1 DOWNTO 0)), -- selects the analog sample memory for reading data from
            iv_rd_addr       			=> unsigned(slv_reg12_rd_addr(C_MEM_ADDR_WIDTH - 1 DOWNTO 0)), -- memory address for reading sample data	
			ov_sample_to_send 			=> slv_reg13_sample_to_send(C_DATA_WIDTH - 1 DOWNTO 0), -- output data from memory         
			ov_nr_analog_channels  		=> slv_reg14_nr_analog_channels(C_DATA_WIDTH - 1 DOWNTO 0),
            ov_nr_digital_channels 		=> slv_reg15_nr_digital_channels(C_DATA_WIDTH - 1 DOWNTO 0),
            ov_nr_analog_memories  		=> slv_reg16_nr_analog_memories(C_DATA_WIDTH - 1 DOWNTO 0),
            ov_nr_digital_memories 		=> slv_reg17_nr_digital_memories(C_DATA_WIDTH - 1 DOWNTO 0),
            ov_memory_depth        		=> slv_reg18_memory_depth(C_DATA_WIDTH - 1 DOWNTO 0),			
            o_busy          			=> busy, -- active is capture of data is in progress
            o_data_ready    			=> slv_reg20_data_ready(0),			
			o_trigger					=> o_trigger,
			iv_analog_trig_level 		=> t_tracing_analog_data(slv_reg22_analog_trig_level(C_DATA_WIDTH - 1 DOWNTO 0)), -- analog trigger threshold
			iv_ctrl_analog_mux   		=> ctrl_analog_mux,
			o_sample_clk		=> o_sample_clk,
			ov_stream_to_send			=> ov_sample_stream			
            );
			
		o_led <= slv_reg21_led(0);
		ov_nr_rx_pulse <= slv_reg25_nr_rx_pulse; -- config the AXI stream master 			
		o_start_stream <= slv_reg26_start_stream(0); -- load the number of config data and start stream, 
		ov_nr_sample <= slv_reg8_nr_of_samples;
		
		slv_reg19_busy(0) <= busy;
		o_busy <= busy;


	-- select the rd_addr using interface	
		process (S_AXI_ACLK)
		begin
			if (rising_edge(S_AXI_ACLK)) then 
				auto_arm_i   <= auto_arm OR slv_reg7_arm(0);
				auto_single_shot_i <= auto_single_shot OR slv_reg1_single_shot_toggle(0);
				if (slv_reg27_type_stream(0) = '0') then 
					auto_arm 		 <= i_auto_trigger;
				else
					auto_single_shot <= i_auto_trigger;
				end if;    
			end if;
		end process;
		o_type_stream <= slv_reg27_type_stream(0); -- type of stream 0 is arm and 1 single shot
		
		slv_reg28_rest_samples <= iv_rest_samples;
		slv_reg29_stream_busy(0) <= i_stream_busy;
	-- User logic ends

end arch_imp;
