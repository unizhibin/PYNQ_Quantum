-- ! Use standard library ieee
LIBRARY ieee;

-- ! Use logic elements
USE ieee.std_logic_1164.ALL;
USE ieee.numeric_std.ALL;

USE work.fpga_tracing_pkg.ALL;


ENTITY fpga_tracing_trig IS
    PORT (
        clk  : IN std_logic;
        i_en : IN std_logic;

        i_sample_clk : IN std_logic;

        iv_sel_analog_trig_ch : IN unsigned(C_SEL_ANALOG_CH_WIDTH - 1 DOWNTO 0);
        iv_analog_data        : IN t_tracing_analog_data_signals(C_NR_ANALOG_CHAN - 1 DOWNTO 0);

        iv_analog_trig_level : IN t_tracing_analog_data(C_DATA_WIDTH-1 DOWNTO 0);
        i_analog_trig_ris_en : IN std_logic;
        i_analog_trig_fal_en : IN std_logic;

        iv_binary_ch             : IN std_logic_vector(C_NR_DIGITAL_CHAN - 1 DOWNTO 0);
        iv_binary_ch_ris_trig_en : IN std_logic_vector(C_NR_DIGITAL_CHAN - 1 DOWNTO 0);
        iv_binary_ch_fal_trig_en : IN std_logic_vector(C_NR_DIGITAL_CHAN - 1 DOWNTO 0);

        o_trigger              : OUT std_logic;
        o_sample_clk_trigger   : OUT std_logic;
        ov_analog_data_trigger : OUT t_tracing_analog_data_signals(C_NR_ANALOG_CHAN - 1 DOWNTO 0);
        ov_binary_ch_trigger   : OUT std_logic_vector(C_NR_DIGITAL_CHAN - 1 DOWNTO 0)
        );

END ENTITY;


ARCHITECTURE rtl OF fpga_tracing_trig IS

    -- delay data signals because of trigger delay
    CONSTANT
        C_SIGNAL_DELAY
        : integer := 4;
    -- delay binary trigger generation because the analog trigger generation needs more clock cycles
    CONSTANT
        C_BINARY_TRIGGER_DELAY
        : integer := 1;
    -- delay the sample clock so that it is in sync with the trigger signal
    CONSTANT
        C_SAMPLE_CLK_DELAY
        : integer := 3;

    SIGNAL
        analog_data_muxed
        : t_tracing_analog_data (C_DATA_WIDTH-1 DOWNTO 0) := (OTHERS => '0');
    SIGNAL
        analog_trigger,
        trigger_i
        : std_logic := '0';
    SIGNAL
        binary_re_trigger,
        binary_fe_trigger
        : std_logic_vector(C_NR_DIGITAL_CHAN - 1 DOWNTO 0) := (OTHERS => '0');

    TYPE
        t_binary_ch_reg
        IS ARRAY (C_BINARY_TRIGGER_DELAY DOWNTO 0) OF std_logic_vector(C_NR_DIGITAL_CHAN - 1 DOWNTO 0);
    SIGNAL
        binary_ch_reg
        : t_binary_ch_reg := (OTHERS => (OTHERS => '0'));
    SIGNAL
        analog_data_sample_clk
        : t_tracing_analog_data_signals(C_NR_ANALOG_CHAN - 1 DOWNTO 0) := (OTHERS => (OTHERS => '0'));
    SIGNAL
        binary_ch_sample_clk
        : std_logic_vector(C_NR_DIGITAL_CHAN - 1 DOWNTO 0) := (OTHERS => '0');

    TYPE
        t_analog_data_trigger
        IS ARRAY (C_SIGNAL_DELAY - 1 DOWNTO 0) OF t_tracing_analog_data_signals(C_NR_ANALOG_CHAN - 1 DOWNTO 0);
    SIGNAL
        analog_data_trigger
        : t_analog_data_trigger := (OTHERS => (OTHERS => (OTHERS => '0')));
    TYPE
        t_binary_ch_trigger
        IS ARRAY (C_SIGNAL_DELAY - 1 DOWNTO 0) OF std_logic_vector(C_NR_DIGITAL_CHAN - 1 DOWNTO 0);
    SIGNAL
        binary_ch_trigger
        : t_binary_ch_trigger := (OTHERS => (OTHERS => '0'));
    SIGNAL
        sample_clk_reg
        : std_logic_vector(C_SAMPLE_CLK_DELAY DOWNTO 0) := (OTHERS => '0');
BEGIN

-- sync signals to sample clock domain
    prcs_sync_sigs : PROCESS (clk)
    BEGIN
        IF rising_edge(clk) THEN
            IF i_sample_clk = '1' THEN
                analog_data_sample_clk <= iv_analog_data;
                binary_ch_sample_clk   <= iv_binary_ch;
            END IF;
        END IF;
    END PROCESS;


-- Select the analog signal which should be used for the trigger condition

    inst_multiplexer_x_to_1 : ENTITY work.fpga_tracing_multiplexer_x_to_1(rtl)
        GENERIC MAP (
            G_NR_CHANNELS    => C_NR_ANALOG_CHAN,
            G_CTRL_MUX_WIDTH => C_SEL_ANALOG_CH_WIDTH
            )
        PORT MAP (
            iv_ctrl_mux => iv_sel_analog_trig_ch,
            iv_mux_data => analog_data_sample_clk,
            ov_mux_data => analog_data_muxed
            );

-- Generates a trigger signal when the analog trigger condition is met

    inst_comparator_analog_signals : ENTITY work.fpga_tracing_trig_analog_compare_trig(rtl)
        PORT MAP (
            clk                  => clk,
            i_en                 => i_en,
            i_analog_trig_ris_en => i_analog_trig_ris_en,
            i_analog_trig_fal_en => i_analog_trig_fal_en,

            iv_analog_ch         => analog_data_muxed,
            iv_analog_trig_level => iv_analog_trig_level,

            o_analog_trigger => analog_trigger
            );

-- Generates a trigger pulse if either the analog or binary trigger condition
-- is met.
    trigger_process : PROCESS (clk)
    BEGIN
        IF (rising_edge(clk)) THEN
            binary_ch_reg     <= binary_ch_reg(binary_ch_reg'high - 1 DOWNTO 0) & binary_ch_sample_clk;
            binary_re_trigger <= binary_ch_reg(binary_ch_reg'high - 1) AND (NOT binary_ch_reg(binary_ch_reg'high)) AND iv_binary_ch_ris_trig_en;  -- bitwise and of signals
            binary_fe_trigger <= (NOT binary_ch_reg(binary_ch_reg'high - 1)) AND binary_ch_reg(binary_ch_reg'high) AND iv_binary_ch_fal_trig_en;  -- bitwise and of signals

            IF ((analog_trigger = '1') OR
                (unsigned(binary_re_trigger) /= 0) OR
                (unsigned(binary_fe_trigger) /= 0)) THEN
                trigger_i <= '1';
            ELSE
                trigger_i <= '0';
            END IF;
        END IF;
    END PROCESS;


-- delay signal to sync them to trigger
    prcs_sync_sig_to_trigger : PROCESS (clk)
    BEGIN
        IF rising_edge(clk) THEN
            analog_data_trigger <= analog_data_trigger(analog_data_trigger'high -1 DOWNTO 0) & analog_data_sample_clk;
            binary_ch_trigger   <= binary_ch_trigger(binary_ch_trigger'high - 1 DOWNTO 0) & binary_ch_sample_clk;
            sample_clk_reg      <= sample_clk_reg(sample_clk_reg'high -1 DOWNTO 0) & i_sample_clk;
        END IF;
    END PROCESS;


    o_trigger              <= trigger_i;
    o_sample_clk_trigger   <= sample_clk_reg(sample_clk_reg'high);
    ov_analog_data_trigger <= analog_data_trigger(analog_data_trigger'high);
    ov_binary_ch_trigger   <= binary_ch_trigger(binary_ch_trigger'high);

END ARCHITECTURE;
