----------------------------------------------------------------------------------
-- Company: university of stuttgart
-- Engineer: Zhibin Zhao
-- 
-- Create Date: 24.07.2022 12:52:56
-- Design Name: 
-- Module Name: tb_dma_master - Behavioral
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
-- 
----------------------------------------------------------------------------------


LIBRARY ieee;
LIBRARY work;
USE ieee.MATH_REAL.ALL;
USE ieee.NUMERIC_STD.ALL;
USE ieee.std_logic_1164.ALL;
USE work.fpga_tracing_pkg.ALL;


entity tb_dma_master is
--  Port ( ); 
end tb_dma_master;

architecture Behavioral of tb_dma_master is
	-- Width of S_AXI data bus
	CONSTANT
	C_M_AXIS_TDATA_WIDTH
	: integer 	:= 128;
	CONSTANT
	C_S_AXI_DATA_WIDTH
	: integer	:= 32;
-- only for test bench time 
    CONSTANT
        C_CLK_PERIOD
        : time := 4 ns;
    CONSTANT
        C_DELTA_TIME
        : time := 1 ps;

    SIGNAL
        clk,
        i_en,
		i_single_shot,
        i_analog_trig_fal_en,
        i_analog_trig_ris_en,
        i_arm,
		auto_trigger_i
        : std_logic := '0';
    SIGNAL
        iv_analog_trig_level
        : t_tracing_analog_data (C_DATA_WIDTH - 1 DOWNTO 0) := (OTHERS => '0');
    SIGNAL
        iv_delay
        : signed (C_DATA_WIDTH - 1 DOWNTO 0) := (OTHERS => '0');
    SIGNAL
        iv_step
        : unsigned(C_DATA_WIDTH - 1 DOWNTO 0) := (OTHERS => '0');
    SIGNAL
        iv_select_memory
        : unsigned(C_DATA_WIDTH - 1 DOWNTO 0) := (OTHERS => '0');
    SIGNAL
        iv_nr_of_samples
        : unsigned(C_DATA_WIDTH - 1 DOWNTO 0) := (OTHERS => '0');
    SIGNAL
        iv_ctrl_analog_mux
        : t_tracing_ctrl_data(C_NR_ANALOG_MEMORIES - 1 DOWNTO 0) := (OTHERS => (OTHERS => '0'));
    SIGNAL
        iv_binary_ch,
        iv_binary_ch_fal_trig_en,
        iv_binary_ch_ris_trig_en
        : std_logic_vector (C_NR_DIGITAL_CHAN - 1 DOWNTO 0) := (OTHERS => '0');
    SIGNAL
        iv_sel_analog_trig_ch
        : unsigned(C_SEL_ANALOG_CH_WIDTH - 1 DOWNTO 0) := (OTHERS => '0');
    SIGNAL
        iv_analog_data
        : t_tracing_analog_data_signals(C_NR_ANALOG_CHAN - 1 DOWNTO 0) := (OTHERS => (OTHERS => '0'));
    SIGNAL
        iv_rd_addr
        : unsigned(C_MEM_ADDR_WIDTH - 1 DOWNTO 0) := (OTHERS => '0');

    SIGNAL
		stream_sample_valid_i,
        busy_i,
        o_data_ready,
		m00_axis_tvalid,
		m00_axis_tlast,
		m00_axis_tready
        : std_logic;
	SIGNAL
		stream_to_send_i
		: t_tracing_analog_data_signals(C_NR_ANALOG_CHAN - 1 DOWNTO 0) := (OTHERS => (OTHERS => '0'));
	
	signal
		ov_axis_tstrb
		: std_logic_vector (7 downto 0):= (others => '0');
	signal
		ov_axis_tdata
		: std_logic_vector (C_STREAM_DATA_WIDTH - 1 downto 0):= (others => '0');
	signal
		start_stream_i,
		load_nr_pulse_i,
		rstn,
		trigger_i
		: std_logic := '0';
	signal
		nr_rx_pulse_i
		: std_logic_vector(C_S_AXI_DATA_WIDTH - 1 downto 0):= (others => '0');
	signal
		m00_axis_tdata
		: std_logic_vector(C_M_AXIS_TDATA_WIDTH - 1 downto 0):= (others => '0');
	signal
		sample_to_send_i
		: std_logic_vector(C_DATA_WIDTH - 1 downto 0):= (others => '0');
		
	signal rest_samples		:  std_logic_vector(C_S_AXI_DATA_WIDTH - 1 downto 0):= (others => '0');
	-- stream master busy signal
	signal stream_busy		:  std_logic:= '0';
	
begin
    -- instantiation of the fpga_tracing component
    fpga_tracing_inst : ENTITY work.fpga_tracing(rtl)
        GENERIC MAP 
		(
            G_SELECT_MEMORY_WIDTH => C_SELECT_MEMORY_WIDTH
        )
        PORT MAP 
		(
            clk           		  	 => clk,  -- connection with the signal, signal like a wire
            i_en          		  	 => i_en,
            i_single_shot 		 	 => '0',
            iv_analog_data        	 => iv_analog_data,
            iv_sel_analog_trig_ch 	 => iv_sel_analog_trig_ch,
            iv_analog_trig_level  	 => iv_analog_trig_level,
            i_analog_trig_ris_en  	 => i_analog_trig_ris_en,
            i_analog_trig_fal_en  	 => i_analog_trig_fal_en,
            iv_ctrl_analog_mux    	 => iv_ctrl_analog_mux,
            iv_binary_ch             => iv_binary_ch,
            iv_binary_ch_ris_trig_en => iv_binary_ch_ris_trig_en,
            iv_binary_ch_fal_trig_en => iv_binary_ch_fal_trig_en,
            i_arm            		 => auto_trigger_i,
            iv_nr_of_samples 		 => iv_nr_of_samples(18 downto 0),
            iv_step          		 => iv_step,
            iv_delay         		 => iv_delay,
            iv_select_memory 		 => iv_select_memory(2 downto 0),
            iv_rd_addr       		 => iv_rd_addr(iv_rd_addr'length - 1 downto 0),
            ov_sample_to_send 		 => sample_to_send_i,
			o_sample_clk			 => stream_sample_valid_i,
			ov_stream_to_send 		 => stream_to_send_i,
            o_busy          		 => busy_i,
            o_data_ready    		 => o_data_ready,
			o_trigger 				 => trigger_i
        );

-- Instantiation of Axi Bus Interface M00_AXIS
fpga_tracing_v2_0_M00_AXIS_inst : ENTITY work.fpga_tracing_v2_0_M00_AXIS(implementation)
		generic map
		(
			C_S_AXI_DATA_WIDTH		 => 32,	
			C_M_AXIS_TDATA_WIDTH	 => C_M_AXIS_TDATA_WIDTH
		)
		port map 
		(									
			iv_sample_stream 		 => stream_to_send_i,			  -- output data to streaming interface	analog data
			i_sample_clk 			 => stream_sample_valid_i,		  -- write memory enable			
			i_start_stream			 => start_stream_i,				  -- start config and trigger
			iv_nr_rx_pulse			 => nr_rx_pulse_i,				  -- config the number of rx pulse
			o_auto_trigger			 => auto_trigger_i,				  -- if actuell package finish trigger the next
			i_busy					 => busy_i,
			iv_nr_sample			 => std_logic_vector(iv_nr_of_samples),
			i_type_stream			 => '1',
			i_trigger 				 => trigger_i,
			M_AXIS_ACLK				 => clk,
			M_AXIS_ARESETN			 => rstn,
			M_AXIS_TVALID			 => m00_axis_tvalid,
			M_AXIS_TDATA			 => m00_axis_tdata,
			M_AXIS_TSTRB			 => open,
			M_AXIS_TLAST			 => m00_axis_tlast,
			M_AXIS_TREADY			 => m00_axis_tready
		);
-- 	control signal 	
	
	m00_axis_tready	<= '1';
	rstn <= '1';
	
	PROCESS -- system reference clock
	BEGIN
		clk <= '1';
		WAIT FOR C_CLK_PERIOD/2;
		clk <= '0';
		WAIT FOR C_CLK_PERIOD/2;
	END PROCESS;
	
	finish_sim_time : PROCESS
        VARIABLE v_data : integer := 0;
    BEGIN
        iv_step                  <= to_unsigned(4, C_DATA_WIDTH);
		nr_rx_pulse_i			 <= std_logic_vector(to_unsigned(1, C_S_AXI_DATA_WIDTH));
		
        WAIT FOR 100 ns;
        iv_analog_trig_level     <= t_tracing_analog_data(std_logic_vector(to_unsigned(1024, C_DATA_WIDTH)));
        iv_sel_analog_trig_ch    <= to_unsigned(1, C_SEL_ANALOG_CH_WIDTH);
        i_analog_trig_fal_en     <= '0';
        i_analog_trig_ris_en     <= '1';
        iv_binary_ch             <= (OTHERS => '0');
        iv_nr_of_samples         <= to_unsigned(16, iv_nr_of_samples'length);
        iv_delay                 <= to_signed(0, iv_delay'length);
        iv_binary_ch_ris_trig_en <= std_logic_vector(to_unsigned(0, C_NR_DIGITAL_CHAN));
        iv_binary_ch_fal_trig_en <= std_logic_vector(to_unsigned(0, C_NR_DIGITAL_CHAN));
        i_en                     <= '1';
		
		start_stream_i <= '1', '0' AFTER C_CLK_PERIOD + C_DELTA_TIME; --pulse
		--i_arm <= '1', '0' AFTER C_CLK_PERIOD + C_DELTA_TIME;

        WAIT UNTIL rising_edge(busy_i);
        FOR i IN 1 TO 32768 LOOP
            iv_analog_data(1) <= t_tracing_analog_data(std_logic_vector(to_unsigned(v_data, C_DATA_WIDTH)));
            FOR i IN 1 TO to_integer(iv_step) LOOP
                WAIT UNTIL rising_edge(clk);
            END LOOP;
            v_data := v_data + 1;
        END LOOP;
        --iv_binary_ch(0)   <= '1';
        --iv_analog_data(0) <= t_tracing_analog_data(std_logic_vector(to_unsigned(2000, C_DATA_WIDTH)));
		
        -- WAIT UNTIL rising_edge(o_data_ready);

        iv_select_memory <= to_unsigned(1, iv_select_memory'length);
        FOR i IN 0 TO to_integer(iv_nr_of_samples) - 1 LOOP
            iv_rd_addr <= to_unsigned(i, C_MEM_ADDR_WIDTH);
            WAIT UNTIL rising_edge(clk);
        END LOOP;

        WAIT FOR 65536 * C_CLK_PERIOD;

        --i_arm  <= '1', '0' AFTER C_CLK_PERIOD + C_DELTA_TIME;
		--start_stream_i <= '1', '0' AFTER C_CLK_PERIOD + C_DELTA_TIME;
		
        WAIT FOR 363000 * C_CLK_PERIOD;
        ASSERT false
            REPORT "simulation finished"
            SEVERITY failure;
    END PROCESS finish_sim_time;
	
end Behavioral;
