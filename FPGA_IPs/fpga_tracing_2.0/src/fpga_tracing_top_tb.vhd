
LIBRARY ieee;
LIBRARY work;
USE ieee.MATH_REAL.ALL;
USE ieee.NUMERIC_STD.ALL;
USE ieee.std_logic_1164.ALL;
USE work.fpga_tracing_pkg.ALL;


ENTITY fpga_tracing_top_tb IS
END;


ARCHITECTURE fpga_tracing_top_tb_arch OF fpga_tracing_top_tb IS
    CONSTANT
        C_CLK_PERIOD
        : time := 9 ns;
    CONSTANT
        C_DELTA_TIME
        : time := 1 ps;
    SIGNAL
        clk,
        i_en,
        i_analog_trig_fal_en,
        i_analog_trig_ris_en,
        i_arm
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
        : unsigned(C_SELECT_MEMORY_WIDTH - 1 DOWNTO 0) := (OTHERS => '0');
    SIGNAL
        iv_nr_of_samples
        : unsigned(C_MEM_ADDR_WIDTH DOWNTO 0) := (OTHERS => '0');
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
        iv_rd_addr,
		iv_rd_stream_addr
        : unsigned(C_MEM_ADDR_WIDTH - 1 DOWNTO 0) := (OTHERS => '0');

    SIGNAL
        ov_sample_to_send
        : std_logic_vector (C_DATA_WIDTH - 1 DOWNTO 0);
    SIGNAL
		stream_sample_valid_i,
        o_busy,
        o_data_ready,
		o_axis_tvalid,
		o_axis_tlast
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
	
BEGIN


    DUT : ENTITY work.fpga_tracing_top(rtl)
        PORT MAP
        (
            clk           => clk,
            i_en          => i_en,
            i_single_shot => i_arm,

            iv_analog_data           => iv_analog_data,
            iv_sel_analog_trig_ch    => iv_sel_analog_trig_ch,
            iv_analog_trig_level     => iv_analog_trig_level,
            i_analog_trig_ris_en     => i_analog_trig_ris_en,
            i_analog_trig_fal_en     => i_analog_trig_fal_en,
            iv_ctrl_analog_mux       => iv_ctrl_analog_mux,
            iv_binary_ch             => iv_binary_ch,
            iv_binary_ch_ris_trig_en => iv_binary_ch_ris_trig_en,
            iv_binary_ch_fal_trig_en => iv_binary_ch_fal_trig_en,
            i_arm                    => '0',
            iv_nr_of_samples         => iv_nr_of_samples,
            iv_step                  => iv_step,
            iv_delay                 => iv_delay,
            iv_select_memory         => iv_select_memory,
            iv_rd_addr               => iv_rd_addr,
            ov_sample_to_send        => ov_sample_to_send,
			
			o_stream_sample_valid 	 => stream_sample_valid_i,  
			ov_stream_to_send		 =>	stream_to_send_i,
            
			ov_nr_digital_channels   => OPEN,
            ov_nr_analog_memories    => OPEN,
            ov_nr_digital_memories   => OPEN,
            ov_memory_depth          => OPEN,
            o_busy                   => o_busy,
            o_data_ready             => o_data_ready,
            ov_nr_analog_channels    => OPEN
            ) ;
			
		DUT1: 	ENTITY work.AXI_TRACING_v1_0_M00_AXIS(implementation)
		generic map 
		(
			C_S_AXI_DATA_WIDTH		=> 32,	
			C_M_AXIS_TDATA_WIDTH	=> 64,
			C_M_START_COUNT			=> 32
		)
		port map 
		(
			i_data_ready				=> o_data_ready,									  -- output data valid
			iv_sample_stream 			=> stream_to_send_i,			  -- output data to streaming interface		
			i_start_stream				=> i_arm,
			i_stream_sample_valid		=> stream_sample_valid_i,
			M_AXIS_ACLK					=> clk,
			M_AXIS_ARESETN				=> '1',
			M_AXIS_TVALID				=> o_axis_tvalid,
			M_AXIS_TDATA				=> ov_axis_tdata,
			M_AXIS_TSTRB				=> ov_axis_tstrb,
			M_AXIS_TLAST				=> o_axis_tlast,
			M_AXIS_TREADY				=> '1'
		);

    clk <= NOT clk AFTER C_CLK_PERIOD / 2;

    finish_sim_time : PROCESS
        VARIABLE v_data : integer := 0;
    BEGIN
        iv_step                  <= to_unsigned(2, C_DATA_WIDTH);
        WAIT FOR 100 ns;
        iv_analog_trig_level     <= t_tracing_analog_data(std_logic_vector(to_unsigned(10, C_DATA_WIDTH)));
        iv_sel_analog_trig_ch    <= to_unsigned(1, C_SEL_ANALOG_CH_WIDTH);
        i_analog_trig_fal_en     <= '0';
        i_analog_trig_ris_en     <= '1';
        iv_ctrl_analog_mux(0)    <= to_unsigned(0, C_SEL_ANALOG_CH_WIDTH);
        iv_ctrl_analog_mux(1)    <= to_unsigned(1, C_SEL_ANALOG_CH_WIDTH);
        iv_ctrl_analog_mux(2)    <= to_unsigned(2, C_SEL_ANALOG_CH_WIDTH);
        iv_ctrl_analog_mux(3)    <= to_unsigned(3, C_SEL_ANALOG_CH_WIDTH);
        iv_binary_ch             <= (OTHERS => '0');
        iv_nr_of_samples         <= to_unsigned(32768, iv_nr_of_samples'length);
        iv_delay                 <= to_signed(-6, iv_delay'length);
        iv_binary_ch_ris_trig_en <= std_logic_vector(to_unsigned(0, C_NR_DIGITAL_CHAN));
        iv_binary_ch_fal_trig_en <= std_logic_vector(to_unsigned(0, C_NR_DIGITAL_CHAN));
        iv_step                  <= to_unsigned(5, C_DATA_WIDTH);
        i_en                     <= '1';

        i_arm <= '1', '0' AFTER C_CLK_PERIOD + C_DELTA_TIME;
        WAIT UNTIL rising_edge(o_busy);
        FOR i IN 1 TO 32768 LOOP
            iv_analog_data(1) <= t_tracing_analog_data(std_logic_vector(to_unsigned(v_data, C_DATA_WIDTH)));
            FOR i IN 1 TO to_integer(iv_step) LOOP
                WAIT UNTIL rising_edge(clk);
            END LOOP;
            v_data := v_data + 1;
        END LOOP;
        iv_binary_ch(0)   <= '1';
        iv_analog_data(1) <= t_tracing_analog_data(std_logic_vector(to_unsigned(30, C_DATA_WIDTH)));
        -- WAIT UNTIL rising_edge(o_data_ready);

        -- iv_select_memory <= to_unsigned(1, iv_select_memory'length);
        -- FOR i IN 0 TO to_integer(iv_nr_of_samples) - 1 LOOP
            -- iv_rd_addr <= to_unsigned(i, C_MEM_ADDR_WIDTH);
            -- WAIT UNTIL rising_edge(clk);
        -- END LOOP;

        WAIT FOR 10 * C_CLK_PERIOD;
        iv_nr_of_samples <= to_unsigned(32768, iv_nr_of_samples'length);
        iv_delay         <= to_signed(0, iv_delay'length);
        WAIT FOR 33000 * C_CLK_PERIOD;

        i_arm  <= '1', '0' AFTER C_CLK_PERIOD + C_DELTA_TIME;
        WAIT FOR 33000 * C_CLK_PERIOD;		
        -- WAIT UNTIL rising_edge(o_busy);
        -- WAIT UNTIL rising_edge(clk);
        -- v_data := 0;
        -- WHILE o_busy = '1' LOOP
            -- iv_analog_data(1) <= t_tracing_analog_data(std_logic_vector(to_unsigned(v_data, C_DATA_WIDTH)));
            -- FOR i IN 1 TO to_integer(iv_step) LOOP
                -- WAIT UNTIL rising_edge(clk);
            -- END LOOP;
            -- v_data := v_data + 1;
        -- END LOOP;

        -- iv_select_memory <= to_unsigned(1, iv_select_memory'length);
        -- FOR i IN 0 TO to_integer(iv_nr_of_samples) - 1 LOOP
            -- iv_rd_addr <= to_unsigned(i, C_MEM_ADDR_WIDTH);
            -- WAIT UNTIL rising_edge(clk);
        -- END LOOP;
		
        -- -- start with negative delay
        -- iv_analog_trig_level <= t_tracing_analog_data(std_logic_vector(to_unsigned(291, C_DATA_WIDTH)));
        -- iv_sel_analog_trig_ch <= to_unsigned(0, C_DATA_WIDTH);
        -- i_analog_trig_fal_en <= '0';
        -- i_analog_trig_ris_en <= '1';
        -- iv_ctrl_analog_mux(0) <= to_unsigned(2, C_SEL_ANALOG_CH_WIDTH);
        -- iv_ctrl_analog_mux(1) <= to_unsigned(1, C_SEL_ANALOG_CH_WIDTH);
        -- iv_ctrl_analog_mux(2) <= to_unsigned(0, C_SEL_ANALOG_CH_WIDTH);
        -- iv_ctrl_analog_mux(3) <= to_unsigned(4, C_SEL_ANALOG_CH_WIDTH);
        -- iv_nr_of_samples <= to_unsigned(8, C_DATA_WIDTH);
        -- iv_delay <= to_signed(-63, iv_delay'length);
        -- iv_binary_ch_ris_trig_en <= std_logic_vector(to_unsigned(1, C_NR_DIGITAL_CHAN));
        -- iv_step <= to_unsigned(2, C_DATA_WIDTH);
        -- i_en <= '1';

        -- i_arm <= '1', '0' after C_CLK_PERIOD + C_DELTA_TIME;
        -- wait until rising_edge(clk);
        -- WHILE o_busy /= '1' LOOP
        -- iv_analog_data(0) <= t_tracing_analog_data(std_logic_vector(to_unsigned(v_data, C_DATA_WIDTH)));
        -- wait until rising_edge(clk);
        -- wait until rising_edge(clk);
        -- v_data := v_data + 1;
        -- END LOOP;
        -- WHILE o_busy /= '0' LOOP
        -- iv_analog_data(0) <= t_tracing_analog_data(std_logic_vector(to_unsigned(v_data, C_DATA_WIDTH)));
        -- wait until rising_edge(clk);
        -- wait until rising_edge(clk);
        -- v_data := v_data + 1;
        -- END LOOP;

        -- iv_select_memory <= to_unsigned(0, iv_select_memory'length);
        -- iv_rd_addr <= to_unsigned(0, C_MEM_ADDR_WIDTH);
        -- wait until rising_edge(clk);
        -- wait until rising_edge(clk);

        -- WAIT UNTIL rising_edge(clk);
        ASSERT false
            REPORT "simulation finished"
            SEVERITY failure;
    END PROCESS finish_sim_time;

END;

