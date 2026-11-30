library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;
use work.fpga_tracing_pkg.ALL;
entity fpga_tracing_v2_0 is
	generic (
		-- Users to add parameters here
		C_ADC_WIDTH				: integer 	:= 18;
		C_DIGITAL_WIDTH			: integer   := 1;
		-- User parameters ends
		-- Do not modify the parameters beyond this line

		-- Parameters of Axi Slave Bus Interface S00_AXI
		C_S00_AXI_DATA_WIDTH	: integer	:= 32;
		C_S00_AXI_ADDR_WIDTH	: integer	:= 10;

		-- Parameters of Axi Master Bus Interface M00_AXIS
		C_M00_AXIS_TDATA_WIDTH	: integer	:= C_STREAM_DATA_WIDTH
	);
	port (
		-- Users to add ports here
		o_led_tracing	: out std_logic;
		iv_analog_ch_0 	: in std_logic_vector(C_ADC_WIDTH - 1 DOWNTO 0);
		iv_analog_ch_1 	: in std_logic_vector(C_ADC_WIDTH - 1 DOWNTO 0);
		-- iv_analog_ch_2 	: in std_logic_vector(C_ADC_WIDTH - 1 DOWNTO 0);
		-- iv_analog_ch_3 	: in std_logic_vector(C_ADC_WIDTH - 1 DOWNTO 0);
		iv_binary 		: in std_logic_vector(C_DIGITAL_WIDTH - 1 DOWNTO 0);
		-- User ports ends
		-- Do not modify the ports beyond this line


		-- Ports of Axi Slave Bus Interface S00_AXI
		s00_axi_aclk	: in std_logic;
		s00_axi_aresetn	: in std_logic;
		s00_axi_awaddr	: in std_logic_vector(C_S00_AXI_ADDR_WIDTH-1 downto 0);
		s00_axi_awprot	: in std_logic_vector(2 downto 0);
		s00_axi_awvalid	: in std_logic;
		s00_axi_awready	: out std_logic;
		s00_axi_wdata	: in std_logic_vector(C_S00_AXI_DATA_WIDTH-1 downto 0);
		s00_axi_wstrb	: in std_logic_vector((C_S00_AXI_DATA_WIDTH/8)-1 downto 0);
		s00_axi_wvalid	: in std_logic;
		s00_axi_wready	: out std_logic;
		s00_axi_bresp	: out std_logic_vector(1 downto 0);
		s00_axi_bvalid	: out std_logic;
		s00_axi_bready	: in std_logic;
		s00_axi_araddr	: in std_logic_vector(C_S00_AXI_ADDR_WIDTH-1 downto 0);
		s00_axi_arprot	: in std_logic_vector(2 downto 0);
		s00_axi_arvalid	: in std_logic;
		s00_axi_arready	: out std_logic;
		s00_axi_rdata	: out std_logic_vector(C_S00_AXI_DATA_WIDTH-1 downto 0);
		s00_axi_rresp	: out std_logic_vector(1 downto 0);
		s00_axi_rvalid	: out std_logic;
		s00_axi_rready	: in std_logic;

		-- Ports of Axi Master Bus Interface M00_AXIS
		m00_axis_aclk	: in std_logic;
		m00_axis_aresetn: in std_logic;
		m00_axis_tvalid	: out std_logic;
		m00_axis_tdata	: out std_logic_vector(C_M00_AXIS_TDATA_WIDTH-1 downto 0);
		m00_axis_tstrb	: out std_logic_vector((C_M00_AXIS_TDATA_WIDTH/8)-1 downto 0);
		m00_axis_tlast	: out std_logic;
		m00_axis_tready	: in std_logic
	);
end fpga_tracing_v2_0;

architecture arch_imp of fpga_tracing_v2_0 is
	-- component declaration
	component fpga_tracing_v2_0_S00_AXI is
		generic (
		C_S_AXI_DATA_WIDTH	: integer	:= 32;
		C_S_AXI_ADDR_WIDTH	: integer	:= 10
		);
		port (
		o_led					: out std_logic;
        iv_analog_data          : in  t_tracing_analog_data_signals(C_NR_ANALOG_CHAN - 1 DOWNTO 0);  -- analog input data
        iv_binary_ch            : in  std_logic_vector(C_NR_DIGITAL_CHAN - 1 DOWNTO 0);  		  -- binary signals
		o_start_stream			: out std_logic;
		o_sample_clk			: out std_logic; -- write memory enable
		ov_sample_stream 		: out t_tracing_analog_data_signals(C_NR_ANALOG_CHAN - 1 downto 0);			  -- output data to streaming interface 
		ov_nr_rx_pulse			: out std_logic_vector(C_S_AXI_DATA_WIDTH - 1 downto 0);
		i_auto_trigger			: in  std_logic;
		o_busy					: out std_logic;
		ov_nr_sample			: out std_logic_vector(C_S_AXI_DATA_WIDTH - 1 downto 0);
		o_trigger				: out std_logic;
		o_type_stream			: out std_logic;
		iv_rest_samples			: in std_logic_vector(C_S_AXI_DATA_WIDTH - 1 downto 0);
		i_stream_busy			: in std_logic;			
		S_AXI_ACLK		: in std_logic;
		S_AXI_ARESETN	: in std_logic;
		S_AXI_AWADDR	: in std_logic_vector(C_S_AXI_ADDR_WIDTH-1 downto 0);
		S_AXI_AWPROT	: in std_logic_vector(2 downto 0);
		S_AXI_AWVALID	: in std_logic;
		S_AXI_AWREADY	: out std_logic;
		S_AXI_WDATA		: in std_logic_vector(C_S_AXI_DATA_WIDTH-1 downto 0);
		S_AXI_WSTRB		: in std_logic_vector((C_S_AXI_DATA_WIDTH/8)-1 downto 0);
		S_AXI_WVALID	: in std_logic;
		S_AXI_WREADY	: out std_logic;
		S_AXI_BRESP		: out std_logic_vector(1 downto 0);
		S_AXI_BVALID	: out std_logic;
		S_AXI_BREADY	: in std_logic;
		S_AXI_ARADDR	: in std_logic_vector(C_S_AXI_ADDR_WIDTH-1 downto 0);
		S_AXI_ARPROT	: in std_logic_vector(2 downto 0);
		S_AXI_ARVALID	: in std_logic;
		S_AXI_ARREADY	: out std_logic;
		S_AXI_RDATA		: out std_logic_vector(C_S_AXI_DATA_WIDTH-1 downto 0);
		S_AXI_RRESP		: out std_logic_vector(1 downto 0);
		S_AXI_RVALID	: out std_logic;
		S_AXI_RREADY	: in std_logic
		);
	end component fpga_tracing_v2_0_S00_AXI;
	
		signal
		analog_ch_0,
		analog_ch_1
		-- analog_ch_2,
		-- analog_ch_3
		:signed (C_DATA_WIDTH - 1 DOWNTO 0);
		signal
		iv_binary_ch 	
		: std_logic_vector(C_NR_DIGITAL_CHAN - 1 DOWNTO 0);
		signal
		nr_rx_pulse_i,
		ov_nr_sample,
		rest_samples_i
		:std_logic_vector (C_S00_AXI_DATA_WIDTH - 1 downto 0) := (others => '0' );
		
		signal
		start_stream_i,
		sample_clk_i,
		auto_trigger_i,
		busy_i,
		trigger_i,
		type_stream_i,
		stream_busy_i
		:std_logic := '0';
		
		signal
		sample_stream_i
		:t_tracing_analog_data_signals(C_NR_ANALOG_CHAN - 1 downto 0):=(others=>(others => '0'));
	
	component fpga_tracing_v2_0_M00_AXIS is
		generic 
		(
			C_S_AXI_DATA_WIDTH	: integer	:= 32;		
			C_M_AXIS_TDATA_WIDTH	: integer	:= 64
		);
		port 
		(
			i_start_stream			: in std_logic;
			iv_sample_stream 		: in t_tracing_analog_data_signals(C_NR_ANALOG_CHAN - 1 downto 0);			-- output data to streaming interface
			i_sample_clk			: in std_logic;			
			iv_nr_rx_pulse			: in std_logic_vector(C_S00_AXI_DATA_WIDTH - 1 downto 0);
			o_auto_trigger			: out std_logic;
			i_busy					: in std_logic;
			i_trigger				: in std_logic;
			i_type_stream			: in std_logic;
			iv_nr_sample			: in std_logic_vector(C_S_AXI_DATA_WIDTH - 1 downto 0);
			ov_rest_samples			: out std_logic_vector(C_S_AXI_DATA_WIDTH - 1 downto 0);
			o_stream_busy			: out std_logic;			
			M_AXIS_ACLK				: in std_logic;
			M_AXIS_ARESETN			: in std_logic;
			M_AXIS_TVALID			: out std_logic;
			M_AXIS_TDATA			: out std_logic_vector(C_M_AXIS_TDATA_WIDTH-1 downto 0);
			M_AXIS_TSTRB			: out std_logic_vector((C_M_AXIS_TDATA_WIDTH/8)-1 downto 0);
			M_AXIS_TLAST			: out std_logic;
			M_AXIS_TREADY			: in std_logic
		);
	end component fpga_tracing_v2_0_M00_AXIS;

begin
-- Instantiation of Axi Bus Interface S00_AXI
fpga_tracing_v2_0_S00_AXI_inst : fpga_tracing_v2_0_S00_AXI
	generic map (
		C_S_AXI_DATA_WIDTH	=> C_S00_AXI_DATA_WIDTH,
		C_S_AXI_ADDR_WIDTH	=> C_S00_AXI_ADDR_WIDTH
	)
	port map (
		o_led					=> o_led_tracing,
		iv_analog_data(0) 		=> analog_ch_0,
		iv_analog_data(1) 		=> analog_ch_1,
		-- iv_analog_data(2) 		=> analog_ch_2,
		-- iv_analog_data(3) 		=> analog_ch_3,
		iv_binary_ch 			=> iv_binary_ch,
		o_start_stream			=> start_stream_i,
		o_sample_clk 			=> sample_clk_i,
		ov_sample_stream 		=> sample_stream_i,			  -- output data to streaming interface		
		ov_nr_rx_pulse			=> nr_rx_pulse_i,
		i_auto_trigger 			=> auto_trigger_i,
		o_busy					=> busy_i,
		ov_nr_sample			=> ov_nr_sample,
		o_trigger			 	=> trigger_i,
		o_type_stream			=> type_stream_i,
		iv_rest_samples			=> rest_samples_i,
		i_stream_busy			=> stream_busy_i,
		S_AXI_ACLK		=> s00_axi_aclk,
		S_AXI_ARESETN	=> s00_axi_aresetn,
		S_AXI_AWADDR	=> s00_axi_awaddr,
		S_AXI_AWPROT	=> s00_axi_awprot,
		S_AXI_AWVALID	=> s00_axi_awvalid,
		S_AXI_AWREADY	=> s00_axi_awready,
		S_AXI_WDATA		=> s00_axi_wdata,
		S_AXI_WSTRB		=> s00_axi_wstrb,
		S_AXI_WVALID	=> s00_axi_wvalid,
		S_AXI_WREADY	=> s00_axi_wready,
		S_AXI_BRESP		=> s00_axi_bresp,
		S_AXI_BVALID	=> s00_axi_bvalid,
		S_AXI_BREADY	=> s00_axi_bready,
		S_AXI_ARADDR	=> s00_axi_araddr,
		S_AXI_ARPROT	=> s00_axi_arprot,
		S_AXI_ARVALID	=> s00_axi_arvalid,
		S_AXI_ARREADY	=> s00_axi_arready,
		S_AXI_RDATA		=> s00_axi_rdata,
		S_AXI_RRESP		=> s00_axi_rresp,
		S_AXI_RVALID	=> s00_axi_rvalid,
		S_AXI_RREADY	=> s00_axi_rready
	);

-- Instantiation of Axi Bus Interface M00_AXIS
fpga_tracing_v2_0_M00_AXIS_inst : fpga_tracing_v2_0_M00_AXIS
	generic map (
		C_S_AXI_DATA_WIDTH		=> C_S00_AXI_DATA_WIDTH,	
		C_M_AXIS_TDATA_WIDTH	=> C_M00_AXIS_TDATA_WIDTH
	)
	port map (
		iv_sample_stream 		=> sample_stream_i,			  -- output data to streaming interface		
		i_sample_clk 			=> sample_clk_i,
		i_start_stream			=> start_stream_i,
		iv_nr_rx_pulse			=> nr_rx_pulse_i,
		o_auto_trigger			=> auto_trigger_i,
		i_busy					=> busy_i,
		iv_nr_sample			=> ov_nr_sample,
		i_trigger				=> trigger_i,
		i_type_stream			=> type_stream_i,
		ov_rest_samples 		=> rest_samples_i,
		o_stream_busy			=> stream_busy_i,
		M_AXIS_ACLK				=> m00_axis_aclk,
		M_AXIS_ARESETN			=> m00_axis_aresetn,
		M_AXIS_TVALID			=> m00_axis_tvalid,
		M_AXIS_TDATA			=> m00_axis_tdata,
		M_AXIS_TSTRB			=> m00_axis_tstrb,
		M_AXIS_TLAST			=> m00_axis_tlast,
		M_AXIS_TREADY			=> m00_axis_tready
	);

	-- Add user logic here
		analog_ch_0<= resize(signed(iv_analog_ch_0),analog_ch_0'length);
		analog_ch_1<= resize(signed(iv_analog_ch_1),analog_ch_1'length);
		-- analog_ch_2<= resize(signed(iv_analog_ch_2),analog_ch_2'length);
		-- analog_ch_3<= resize(signed(iv_analog_ch_3),analog_ch_3'length);
		
		iv_binary_ch<= std_logic_vector(resize(signed(iv_binary),iv_binary_ch'length));
	-- User logic ends

end arch_imp;
