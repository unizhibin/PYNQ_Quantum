-- ! Use standard library ieee
LIBRARY ieee;
-- ! Use logic elements
USE ieee.std_logic_1164.ALL;
-- ! Use numeric functions
USE ieee.numeric_std.ALL;
USE ieee.math_real.ALL;
USE work.fpga_tracing_pkg.ALL;

ENTITY fpga_tracing_top IS
    PORT (
        clk           : IN std_logic;
        i_en          : IN std_logic;  -- global trigger signal for trigger generation
        i_single_shot : IN std_logic;   -- sample data immediately

        iv_analog_data        : IN t_tracing_analog_data_signals(C_NR_ANALOG_CHAN - 1 DOWNTO 0);  -- analog input data
        iv_sel_analog_trig_ch : IN unsigned(C_SEL_ANALOG_CH_WIDTH - 1 DOWNTO 0);  -- selects the analog trigger channel
        iv_analog_trig_level  : IN t_tracing_analog_data(C_DATA_WIDTH - 1 DOWNTO 0);  -- analog trigger threshold
        i_analog_trig_ris_en  : IN std_logic;  -- trigger gets fired if input data gets greater than threshold
        i_analog_trig_fal_en  : IN std_logic;  -- trigger gets fired if input data falls below threshold
        iv_ctrl_analog_mux    : IN t_tracing_ctrl_data(C_NR_ANALOG_MEMORIES - 1 DOWNTO 0);  -- selects which analog channel should be recorded (analog memory 0)

        iv_binary_ch             : IN std_logic_vector(C_NR_DIGITAL_CHAN - 1 DOWNTO 0);  -- binary signals
        iv_binary_ch_ris_trig_en : IN std_logic_vector(C_NR_DIGITAL_CHAN - 1 DOWNTO 0);  -- enables high transition trigger for selected binary signals
        iv_binary_ch_fal_trig_en : IN std_logic_vector(C_NR_DIGITAL_CHAN - 1 DOWNTO 0);  -- enables low transition trigger for selected binary signals

        i_arm            : IN std_logic;  -- if armed system will capture data if trigger if fired
        iv_nr_of_samples : IN unsigned(C_MEM_ADDR_WIDTH DOWNTO 0);  -- number of samples to capture
        iv_step          : IN unsigned(C_DATA_WIDTH - 1 DOWNTO 0);  -- controls the sample period
        iv_delay         : IN signed(C_DATA_WIDTH - 1 DOWNTO 0);  -- controls the sample windows in regards to the trigger

        iv_select_memory : IN unsigned(C_SELECT_MEMORY_WIDTH - 1 DOWNTO 0);  -- selects the analog sample memory for reading data from
        iv_rd_addr       : IN unsigned(C_MEM_ADDR_WIDTH - 1 DOWNTO 0);  -- memory address for reading sample data
        ov_sample_to_send : OUT std_logic_vector(C_DATA_WIDTH - 1 DOWNTO 0);  -- output data from memory
		
		o_sample_clk : OUT std_logic;
		ov_stream_to_send : OUT t_tracing_analog_data_signals(C_NR_ANALOG_CHAN - 1 DOWNTO 0); -- output stream data for dma
		
        ov_nr_analog_channels  : OUT std_logic_vector(C_DATA_WIDTH - 1 DOWNTO 0);
        ov_nr_digital_channels : OUT std_logic_vector(C_DATA_WIDTH - 1 DOWNTO 0);
        ov_nr_analog_memories  : OUT std_logic_vector(C_DATA_WIDTH - 1 DOWNTO 0);
        ov_nr_digital_memories : OUT std_logic_vector(C_DATA_WIDTH - 1 DOWNTO 0);
        ov_memory_depth        : OUT std_logic_vector(C_DATA_WIDTH - 1 DOWNTO 0);

        o_busy          : OUT std_logic;  -- active is capture of data is in progress
        o_data_ready    : OUT std_logic;
		o_trigger		: OUT std_logic
        );

END ENTITY;


ARCHITECTURE rtl OF fpga_tracing_top IS
    SIGNAL
        analog_data
        : t_tracing_analog_data_signals(C_NR_ANALOG_CHAN - 1 DOWNTO 0) := (OTHERS => (OTHERS => '0'));
BEGIN

    -- instantiation of the fpga_tracing component

    fpga_tracing_inst : ENTITY work.fpga_tracing(rtl)
        GENERIC MAP (
            G_SELECT_MEMORY_WIDTH => C_SELECT_MEMORY_WIDTH
            )
        PORT MAP (
            clk           => clk,
            i_en          => i_en,
            i_single_shot => i_single_shot,

            iv_analog_data        => iv_analog_data,
            iv_sel_analog_trig_ch => iv_sel_analog_trig_ch,
            iv_analog_trig_level  => iv_analog_trig_level,
            i_analog_trig_ris_en  => i_analog_trig_ris_en,
            i_analog_trig_fal_en  => i_analog_trig_fal_en,
            iv_ctrl_analog_mux    => iv_ctrl_analog_mux,

            iv_binary_ch             => iv_binary_ch,
            iv_binary_ch_ris_trig_en => iv_binary_ch_ris_trig_en,
            iv_binary_ch_fal_trig_en => iv_binary_ch_fal_trig_en,

            i_arm            => i_arm,
            iv_nr_of_samples => iv_nr_of_samples,
            iv_step          => iv_step,
            iv_delay         => iv_delay,

            iv_select_memory => iv_select_memory,
            iv_rd_addr       => iv_rd_addr,
            ov_sample_to_send => ov_sample_to_send,
			
			o_sample_clk => o_sample_clk,
			ov_stream_to_send => ov_stream_to_send,
			
            o_busy          => o_busy,
            o_data_ready    => o_data_ready,
			o_trigger		=> o_trigger
            );

    ov_nr_analog_channels  <= std_logic_vector(to_unsigned(C_NR_ANALOG_CHAN, ov_nr_analog_channels'length));
    ov_nr_digital_channels <= std_logic_vector(to_unsigned(C_NR_DIGITAL_CHAN, ov_nr_digital_channels'length));
    ov_nr_analog_memories  <= std_logic_vector(to_unsigned(C_NR_ANALOG_MEMORIES, ov_nr_analog_memories'length));
    ov_nr_digital_memories <= std_logic_vector(to_unsigned(integer(ceil(real(C_NR_DIGITAL_CHAN) / real(C_DATA_WIDTH))), ov_nr_digital_memories'length));
    ov_memory_depth        <= std_logic_vector(to_unsigned(C_MEM_ADDR_WIDTH, ov_memory_depth'length));

END ARCHITECTURE;
