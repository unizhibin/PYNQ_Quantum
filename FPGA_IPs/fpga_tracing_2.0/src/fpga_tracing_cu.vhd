-- ! Use standard library ieee
LIBRARY ieee;

-- ! Use logic elements
USE ieee.std_logic_1164.ALL;
-- ! Use numeric functions
USE ieee.numeric_std.ALL;

USE work.fpga_tracing_pkg.ALL;


ENTITY fpga_tracing_cu IS
    PORT (
        clk : IN std_logic;

        i_en             : IN std_logic;
        i_arm            : IN std_logic;
        i_single_shot  	 : IN std_logic;
        i_trigger      	 : IN std_logic;
        i_sample_clk   	 : IN std_logic;
        iv_analog_data   : IN t_tracing_analog_data_signals(C_NR_ANALOG_CHAN - 1 DOWNTO 0);
        iv_binary_ch   	 : IN std_logic_vector(C_NR_DIGITAL_CHAN - 1 DOWNTO 0);

        iv_nr_of_samples : IN unsigned(C_MEM_ADDR_WIDTH DOWNTO 0);
        iv_delay         : IN signed(C_DATA_WIDTH - 1 DOWNTO 0);

        o_mem_we         : OUT std_logic;
        ov_mem_wr_addr    : OUT unsigned(C_MEM_ADDR_WIDTH - 1 DOWNTO 0);
        ov_analog_data_cu : OUT t_tracing_analog_data_signals(C_NR_ANALOG_CHAN - 1 DOWNTO 0);
        ov_binary_ch_cu   : OUT std_logic_vector(C_NR_DIGITAL_CHAN - 1 DOWNTO 0);
        ov_ptr_1st_sample : OUT unsigned(C_MEM_ADDR_WIDTH - 1 DOWNTO 0);

        o_busy          : OUT std_logic;
        o_data_ready    : OUT std_logic
        );

END ENTITY;


ARCHITECTURE rtl OF fpga_tracing_cu IS
    TYPE state_t IS (
        conf_s,                         -- prepare for data sampling
        fill_before_trigger_s,  -- if data before trigger should be stored the buffer has to be filled with a specified number of samples
        armed_s,                        -- wait for the trigger
        fill_after_trigger_s,  -- if data should be stored after the trigger the state machine will enter this state
        single_shot_s,                  -- immediately sample data
        finished_s);  -- state machine has sampled data and is ready for a new sample shot
    SIGNAL
        state                           -- state of state machine
        : state_t := finished_s;
    SIGNAL
        ptr_cnt,  -- keeps track of the next memory address where data should be written to
        ptr_1st_sample_i  -- pointer which returns the position of the first valid sample data
        : unsigned(C_DATA_WIDTH - 1 DOWNTO 0) := (OTHERS => '0');
    SIGNAL
        samples_before_trigger,  -- number of samples which should be stored before the trigger signal
        samples_after_trigger,  -- number of samples which should be stored after the trigger signal
        samples_cnt                     -- counter for stored samples in memory
        : unsigned(C_DATA_WIDTH - 1 DOWNTO 0) := (OTHERS => '0');
    SIGNAL
        mem_we_i,     -- write enable signal for writing data to the memory
        busy_i,       -- is set when the module is capturing data
        data_ready_i
            : std_logic := '0';
BEGIN

-- This is the state machine process
-- When the system is armed it will fill the memory with the specified number
-- of samples depending on the selected parameters and the wait for the trigger.
-- After the trigger pulse was received the specified number of samples will be
-- stored after the trigger pulse.
-- The process will return a pointer to the first valid memory address at which
-- the data of the capture frame starts.
    ctrl_proc : PROCESS (clk)
        VARIABLE
            v_no_samples_after_trigger
            : std_logic := '0';
    BEGIN
        IF (rising_edge(clk)) THEN
            mem_we_i <= '0';

            IF samples_after_trigger = 0 THEN
                v_no_samples_after_trigger := '1';
            ELSE
                v_no_samples_after_trigger := '0';
            END IF;

            IF i_en = '0' THEN
                state  <= finished_s;
                busy_i <= '0';
                data_ready_i <= '0';
            ELSE
                busy_i <= '1';
                CASE (state) IS
                    WHEN conf_s =>
                        IF samples_before_trigger = 0 THEN
                            state <= armed_s;
                        ELSE
                            state <= fill_before_trigger_s;
                        END IF;
                    WHEN fill_before_trigger_s =>
                        IF (i_sample_clk = '1') THEN
                            IF samples_cnt = (samples_before_trigger - 1) THEN
                                state <= armed_s;
                            END IF;
                            mem_we_i    <= '1';
                            ptr_cnt     <= ptr_cnt + 1;
                            samples_cnt <= samples_cnt + 1;
                        END IF;
                    WHEN armed_s =>
                        IF (i_trigger = '1') AND
                            (v_no_samples_after_trigger = '1') THEN
                            -- stop recording of samples
                            ptr_1st_sample_i <= ptr_cnt - samples_before_trigger(ptr_1st_sample_i'range) + 1;
                            state            <= finished_s;
                            data_ready_i    <= '1';
                        ELSIF (i_trigger = '1') AND
                            (v_no_samples_after_trigger = '0') AND
                            (i_sample_clk = '1') THEN
                            state    <= fill_after_trigger_s;
                            mem_we_i <= '1';
                            ptr_cnt  <= ptr_cnt + 1;
                        ELSIF (i_trigger = '1') AND
                            (v_no_samples_after_trigger = '0') AND
                            (i_sample_clk = '0') THEN
                            state <= fill_after_trigger_s;
                        ELSIF (i_trigger = '0') AND
                            (i_sample_clk = '1') THEN
                            -- keep memory filled with current values
                            mem_we_i <= '1';
                            ptr_cnt  <= ptr_cnt + 1;
                        ELSE
                            NULL;
                        END IF;
                    WHEN fill_after_trigger_s =>
                        IF (i_sample_clk = '1') THEN
                            IF (samples_cnt = (samples_before_trigger + samples_after_trigger - 1)) THEN
                                ptr_1st_sample_i <= ptr_cnt - iv_nr_of_samples(C_MEM_ADDR_WIDTH - 1 DOWNTO 0) + 1;
                                state            <= finished_s;
                                data_ready_i    <= '1';
                            ELSE
                                mem_we_i    <= '1';
                                ptr_cnt     <= ptr_cnt + 1;
                                samples_cnt <= samples_cnt + 1;
                            END IF;
                        END IF;
                    WHEN single_shot_s =>
                        IF (i_sample_clk = '1') THEN
                            IF (samples_cnt = iv_nr_of_samples) THEN
                                ptr_1st_sample_i <= ptr_cnt - iv_nr_of_samples + 1;
                                state            <= finished_s;
                                data_ready_i     <= '1';
                            ELSE
                                mem_we_i    <= '1';
                                ptr_cnt     <= ptr_cnt + 1;
                                samples_cnt <= samples_cnt + 1;
                            END IF;
                        END IF;
                    WHEN finished_s =>
                        samples_cnt <= (OTHERS => '0');
                        IF (i_arm = '1') THEN
                            state <= conf_s;
                            data_ready_i <= '0';
                        ELSIF i_single_shot = '1' THEN
                            state <= single_shot_s;
                            data_ready_i <= '0';
                        END IF;
                        busy_i <= '0';
                END CASE;
            END IF;
        END IF;
    END PROCESS;


-- This process determines how many signals should be sampled before and after
-- the trigger signal
    sample_times_proc : PROCESS (clk)
        VARIABLE
            v_samples_uneven
            : signed(1 DOWNTO 0) := "00";
    BEGIN
        IF rising_edge(clk) THEN
            IF state = finished_s THEN
                IF iv_nr_of_samples(0) = '1' THEN
                    v_samples_uneven := "01";  -- X"1";
                ELSE
                    v_samples_uneven := "00";  -- X"0";
                END IF;
                IF iv_delay < 0 THEN
                    IF (-iv_delay < signed('0' & iv_nr_of_samples(C_MEM_ADDR_WIDTH DOWNTO 1))) THEN
                        samples_after_trigger <= unsigned(signed('0' & iv_nr_of_samples(C_MEM_ADDR_WIDTH DOWNTO 1)) + iv_delay + v_samples_uneven);
                    ELSE
                        samples_after_trigger <= (OTHERS => '0');
                    END IF;
                    samples_before_trigger <= unsigned(signed('0' & iv_nr_of_samples(C_MEM_ADDR_WIDTH DOWNTO 1)) - iv_delay);
                ELSE
                    IF (iv_delay < signed('0' & iv_nr_of_samples(C_MEM_ADDR_WIDTH DOWNTO 1))) THEN
                        samples_before_trigger <= unsigned(signed('0' & iv_nr_of_samples(C_MEM_ADDR_WIDTH DOWNTO 1)) - iv_delay);
                    ELSE
                        samples_before_trigger <= (OTHERS => '0');
                    END IF;
                    samples_after_trigger <= unsigned(signed('0' & iv_nr_of_samples(C_MEM_ADDR_WIDTH DOWNTO 1)) + iv_delay + v_samples_uneven);
                END IF;
            END IF;
        END IF;
    END PROCESS;


-- pragma translate_off
-- This process is only for simulation
-- It checks wether the chosen values are valid
    prcs_check_valid_input : PROCESS (samples_after_trigger, samples_before_trigger, iv_nr_of_samples, iv_delay)
    BEGIN
        ASSERT to_integer(iv_nr_of_samples) <= 2**C_MEM_ADDR_WIDTH
                                               REPORT "Can't record that many samples (problem with number of samples to record)"
                                               SEVERITY error;
        IF iv_delay < 0 THEN
            ASSERT to_integer(samples_before_trigger) + to_integer(samples_after_trigger) <= 2**C_MEM_ADDR_WIDTH
                                                                                             REPORT "Can't record that many samples (problem with negative delay)"
                                                                                             SEVERITY error;
        END IF;
    END PROCESS;

-- pragma translate_on

    o_mem_we          <= mem_we_i;
    ov_mem_wr_addr    <= ptr_cnt(ov_mem_wr_addr'length - 1 downto 0);
    ov_analog_data_cu <= iv_analog_data;
    ov_binary_ch_cu   <= iv_binary_ch;
    ov_ptr_1st_sample <= ptr_1st_sample_i(ov_ptr_1st_sample'length - 1 downto 0);
    o_busy            <= busy_i;
    o_data_ready      <= data_ready_i;

END ARCHITECTURE;
