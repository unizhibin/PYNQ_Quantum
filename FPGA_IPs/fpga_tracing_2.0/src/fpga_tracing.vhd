-- ! Use standard library ieee
LIBRARY ieee;

-- ! Use logic elements
USE ieee.std_logic_1164.ALL;
-- ! Use numeric functions
USE ieee.numeric_std.ALL;
USE ieee.math_real.ALL;

USE work.fpga_tracing_pkg.ALL;


ENTITY fpga_tracing IS
    GENERIC (
        G_SELECT_MEMORY_WIDTH : integer
        );
    PORT (
        clk           : IN std_logic;
        i_en          : IN std_logic;  -- global enable signal for the trigger generation
        i_single_shot : IN std_logic;   -- sample data immediately

        iv_analog_data        : IN t_tracing_analog_data_signals(C_NR_ANALOG_CHAN - 1 DOWNTO 0);  -- analog input data
        iv_sel_analog_trig_ch : IN unsigned(C_SEL_ANALOG_CH_WIDTH - 1 DOWNTO 0);  -- select analog channel which should be selected as trigger channel
        iv_analog_trig_level  : IN t_tracing_analog_data(C_DATA_WIDTH - 1 DOWNTO 0);  -- trigger level for analog data
        i_analog_trig_ris_en  : IN std_logic;  -- generate trigger if analog input data gets greater than iv_analog_trig_level
        i_analog_trig_fal_en  : IN std_logic;  -- generate trigger if analog input data falls below iv_analog_trig_level
        iv_ctrl_analog_mux    : IN t_tracing_ctrl_data(C_NR_ANALOG_MEMORIES - 1 DOWNTO 0);  -- select which analog channels should be recorded

        iv_binary_ch             : IN std_logic_vector(C_NR_DIGITAL_CHAN - 1 DOWNTO 0);  -- binary input signals
        iv_binary_ch_ris_trig_en : IN std_logic_vector(C_NR_DIGITAL_CHAN - 1 DOWNTO 0);  -- enable trigger when binary input signal changes to high level
        iv_binary_ch_fal_trig_en : IN std_logic_vector(C_NR_DIGITAL_CHAN - 1 DOWNTO 0);  -- enable trigger when binary input signal changes to low level

        i_arm            : IN std_logic;  -- arm fpga_tracing
        iv_nr_of_samples : IN unsigned(C_MEM_ADDR_WIDTH DOWNTO 0);  -- number of samples which should be recorded
        iv_step          : IN unsigned(C_DATA_WIDTH - 1 DOWNTO 0);  -- controls the sample period
        iv_delay         : IN signed(C_DATA_WIDTH - 1 DOWNTO 0);  -- delay of in regards to trigger

        iv_select_memory : IN unsigned(G_SELECT_MEMORY_WIDTH - 1 DOWNTO 0);  -- select memory from which data should be read
        iv_rd_addr       : IN unsigned(C_MEM_ADDR_WIDTH - 1 DOWNTO 0);  -- memory address to read data from
        ov_sample_to_send : OUT std_logic_vector(C_DATA_WIDTH - 1 DOWNTO 0);  -- output sample data
		
		o_sample_clk : OUT std_logic;
		ov_stream_to_send : OUT t_tracing_analog_data_signals(C_NR_ANALOG_CHAN - 1 DOWNTO 0); -- output stream data for dma
        o_busy          : OUT std_logic;    -- module is busy capturing data
        
		o_data_ready    : OUT std_logic;
		o_trigger		: OUT std_logic
        );

END ENTITY;


ARCHITECTURE rtl OF fpga_tracing IS

    SIGNAL
        analog_data_sample_clk,
        analog_data_trigger,
        analog_data_cu
        : t_tracing_analog_data_signals(C_NR_ANALOG_CHAN - 1 DOWNTO 0) := (OTHERS => (OTHERS => '0'));
    SIGNAL
        binary_ch_sample_clk,
        binary_ch_trigger,
        binary_ch_cu
        : std_logic_vector(C_NR_DIGITAL_CHAN - 1 DOWNTO 0) := (OTHERS => '0');

    SIGNAL
        mem_we,         -- write enable signal for writing data to memory
        trigger,        -- trigger signal which starts sampling of data
        sample_clk,                     -- sample clock pulse
        sample_clk_trigger,  -- sample clock synchronous to trigger pulse
        busy_i,
        busy_reg,
        data_ready_i
        : std_logic := '0';
    SIGNAL
        out_mux_analog  -- selected analog signals which should be recorded
        : t_tracing_analog_data_signals(C_NR_ANALOG_MEMORIES - 1 DOWNTO 0) := (OTHERS => (OTHERS => '0'));
    SIGNAL
        out_mem                         -- data output from memories
        : t_tracing_data_signals(C_NR_DIGITAL_MEMORIES + C_NR_ANALOG_MEMORIES - 1 DOWNTO 0) := (OTHERS => (OTHERS => '0'));
    SIGNAL
        binary_signals  -- array used for storing binary data into memory
        : t_tracing_data_signals(C_NR_DIGITAL_MEMORIES - 1 DOWNTO 0) := (OTHERS => (OTHERS => '0'));
    SIGNAL
        mem_wr_addr,    		-- memory address where data should be written to
        rd_addr_mem,    		-- memory address where data should be read from
        ptr_1st_sample  		-- pointer to memory address where first valid sample is stored
        : unsigned(C_MEM_ADDR_WIDTH - 1 DOWNTO 0) := (OTHERS => '0');
	SIGNAL
        sample_to_send_i                -- data which was requested
        : std_logic_vector(C_DATA_WIDTH-1 DOWNTO 0) := (OTHERS => '0');

BEGIN

-- generates a pulses with the selected sample rate

    ins_sample_clk : ENTITY work.fpga_tracing_sample_clk(rtl)
        PORT MAP (
            clk          => clk,
            iv_step      => iv_step,
            o_sample_clk => sample_clk
            );

-- sync signals to sample clock domain
    prcs_sync_signals : PROCESS (clk)
    BEGIN
        IF rising_edge(clk) THEN
            IF sample_clk = '1' THEN
                analog_data_sample_clk <= iv_analog_data;
                binary_ch_sample_clk   <= iv_binary_ch;
            END IF;
        END IF;
    END PROCESS;


-- Generates the trigger signal

    inst_trigger_system : ENTITY work.fpga_tracing_trig(rtl)
        PORT MAP (
					clk  => clk,
					i_en => i_en,

					i_sample_clk => sample_clk,

					iv_sel_analog_trig_ch => iv_sel_analog_trig_ch,
					iv_analog_data        => analog_data_sample_clk,

					iv_analog_trig_level => iv_analog_trig_level,
					i_analog_trig_ris_en => i_analog_trig_ris_en,
					i_analog_trig_fal_en => i_analog_trig_fal_en,

					iv_binary_ch             => binary_ch_sample_clk,
					iv_binary_ch_ris_trig_en => iv_binary_ch_ris_trig_en,
					iv_binary_ch_fal_trig_en => iv_binary_ch_fal_trig_en,

					o_trigger              => trigger,
					o_sample_clk_trigger   => sample_clk_trigger,
					ov_analog_data_trigger => analog_data_trigger,
					ov_binary_ch_trigger   => binary_ch_trigger
				);

-- Stores data to memory and signals when data was captured

    inst_control_unit : ENTITY work.fpga_tracing_cu(rtl)
        PORT MAP (
            clk => clk,

            i_en           => i_en,
            i_arm          => i_arm,
            i_single_shot  => i_single_shot,
            i_trigger      => trigger,
            i_sample_clk   => sample_clk_trigger,
            iv_analog_data => analog_data_trigger,
            iv_binary_ch   => binary_ch_trigger,

            iv_nr_of_samples => iv_nr_of_samples,
            iv_delay         => iv_delay,

            o_mem_we         => mem_we,
            ov_mem_wr_addr    => mem_wr_addr,
            ov_analog_data_cu => analog_data_cu,
            ov_binary_ch_cu   => binary_ch_cu,
            ov_ptr_1st_sample => ptr_1st_sample,

            o_busy          => busy_i,
            o_data_ready    => data_ready_i
            );

-- -- Memory for analog data
    -- gen_analog_data_storage : FOR i IN 0 TO (C_NR_ANALOG_MEMORIES - 1) GENERATE

        -- inst_analog_multiplexer_x_to_1 : ENTITY work.fpga_tracing_multiplexer_x_to_1(rtl)
            -- GENERIC MAP (
                -- G_NR_CHANNELS    => C_NR_ANALOG_CHAN,
                -- G_CTRL_MUX_WIDTH => iv_ctrl_analog_mux(i)'length
                -- )
            -- PORT MAP (
                -- iv_ctrl_mux => iv_ctrl_analog_mux(i),
                -- iv_mux_data => analog_data_cu,
                -- ov_mux_data => out_mux_analog(i)
                -- );


        -- inst_analog_data_memory : ENTITY work.fpga_tracing_mem(rtl)
            -- PORT MAP (
                -- clk        => clk,
                -- iv_data    => std_logic_vector(out_mux_analog(i)),
                -- iv_rd_addr => rd_addr_mem,
                -- iv_wr_addr => mem_wr_addr,
                -- i_wr_en    => mem_we,
                -- ov_q       => out_mem(i)
                -- );
    -- END GENERATE;

-- -- Memory for binary data
    -- gen_binary_data_memory : FOR i IN 0 TO (C_NR_DIGITAL_MEMORIES - 1) GENERATE
        -- assign_full_sig : IF (binary_ch_cu'length - (i * C_DATA_WIDTH) >= C_DATA_WIDTH) GENERATE
            -- binary_signals(i) <= binary_ch_cu(((i + 1) * C_DATA_WIDTH) - 1 DOWNTO i * C_DATA_WIDTH);
        -- END GENERATE assign_full_sig;
        -- assign_part_of_sig : IF (binary_ch_cu'length - (i * C_DATA_WIDTH) < C_DATA_WIDTH) GENERATE
            -- binary_signals(i)(binary_ch_cu'high - (i * C_DATA_WIDTH) DOWNTO 0) <= binary_ch_cu(binary_ch_cu'high DOWNTO i * C_DATA_WIDTH);
        -- END GENERATE assign_part_of_sig;


        -- inst_binary_data_memory : ENTITY work.fpga_tracing_mem(rtl)
            -- PORT MAP (
                -- clk        => clk,
                -- iv_data    => binary_signals(i),
                -- iv_rd_addr => rd_addr_mem,		
                -- iv_wr_addr => mem_wr_addr,
                -- i_wr_en    => mem_we,
                -- ov_q       => out_mem(i + C_NR_ANALOG_MEMORIES)
                -- );
    -- END GENERATE gen_binary_data_memory;

-- External address is compensated by ptr_1st_sample so that first sample data
-- gets returned at external address 0x0.
    prcs_read_memory : PROCESS (clk)
    BEGIN
        IF rising_edge(clk) THEN
            rd_addr_mem        <= iv_rd_addr(C_MEM_ADDR_WIDTH-1 DOWNTO 0) + ptr_1st_sample;
			sample_to_send_i   <= out_mem(to_integer(iv_select_memory));
        END IF;
    END PROCESS;
	
	-- stream data 
	ov_stream_to_send 		<= analog_data_cu;
	o_sample_clk   <= sample_clk;
	
    ov_sample_to_send	    <= sample_to_send_i;
    o_busy                  <= busy_i;
    o_data_ready            <= data_ready_i;
	o_trigger               <= trigger;
	
END ARCHITECTURE;
