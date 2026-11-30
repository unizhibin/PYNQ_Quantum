-- ! Use standard library ieee
LIBRARY ieee;

-- ! Use logic elements
USE ieee.std_logic_1164.ALL;
USE ieee.numeric_std.ALL;

USE work.fpga_tracing_pkg.ALL;


ENTITY fpga_tracing_trig_analog_compare_trig IS
    PORT (
        clk                  : IN std_logic;
        i_en                 : IN std_logic;
        i_analog_trig_ris_en : IN std_logic;
        i_analog_trig_fal_en : IN std_logic;

        iv_analog_ch         : IN t_tracing_analog_data(C_DATA_WIDTH-1 DOWNTO 0);
        iv_analog_trig_level : IN t_tracing_analog_data(C_DATA_WIDTH-1 DOWNTO 0);

        o_analog_trigger : OUT std_logic
        );

END ENTITY;


ARCHITECTURE rtl OF fpga_tracing_trig_analog_compare_trig IS

    SIGNAL
        analog_rising_trigger,  -- trigger signal if analog trigger rising condition is true
        analog_rising_trigger_d1,       -- analog_rising_trigger delayed
        analog_falling_trigger,  -- trigger signal if analog trigger falling condition is true
        analog_falling_trigger_d1,      -- delayed analog_falling_trigger
        analog_trigger_i  -- internal trigger signal if analog trigger condition was fulfilled
        : std_logic := '0';

BEGIN
-- Process which generates a trigger signal for the rising and falling analog
-- trigger condition.
    comparator : PROCESS (clk)
    BEGIN
        IF rising_edge(clk) THEN
            IF (signed(iv_analog_ch) > signed(iv_analog_trig_level)) THEN
                analog_rising_trigger <= '1';
            ELSE
                analog_rising_trigger <= '0';
            END IF;
            analog_rising_trigger_d1 <= analog_rising_trigger;

            IF (signed(iv_analog_ch) < signed(iv_analog_trig_level)) THEN
                analog_falling_trigger <= '1';
            ELSE
                analog_falling_trigger <= '0';
            END IF;
            analog_falling_trigger_d1 <= analog_falling_trigger;
        END IF;
    END PROCESS;


-- If trigger condition is met and trigger is enabled generate a trigger pulse
    prcs_send_trigger : PROCESS (clk)
        VARIABLE
            v_trigger_analog_en_combined  -- combined trigger for analog rising and falling edge trigger enable
            : std_logic_vector(1 DOWNTO 0) := (OTHERS => '0');
    BEGIN
        IF rising_edge(clk) THEN
            v_trigger_analog_en_combined := (i_analog_trig_ris_en & i_analog_trig_fal_en);
            IF i_en = '1' THEN
                CASE (v_trigger_analog_en_combined) IS
                    WHEN b"00" =>
                        analog_trigger_i <= '0';
                    WHEN b"01" =>
                        IF (analog_falling_trigger = '1' AND analog_falling_trigger_d1 = '0') THEN
                            analog_trigger_i <= '1';
                        ELSE
                            analog_trigger_i <= '0';
                        END IF;
                    WHEN b"10" =>
                        IF (analog_rising_trigger = '1' AND analog_rising_trigger_d1 = '0') THEN
                            analog_trigger_i <= '1';
                        ELSE
                            analog_trigger_i <= '0';
                        END IF;
                    WHEN b"11" =>
                        IF ((analog_rising_trigger = '1' AND analog_rising_trigger_d1 = '0') OR
                            (analog_falling_trigger = '1' AND analog_falling_trigger_d1 = '0')) THEN
                            analog_trigger_i <= '1';
                        ELSE
                            analog_trigger_i <= '0';
                        END IF;
                    WHEN OTHERS =>
                        NULL;
                END CASE;
            ELSE
                analog_trigger_i <= '0';
            END IF;
        END IF;
    END PROCESS;


    o_analog_trigger <= analog_trigger_i;


END ARCHITECTURE;
