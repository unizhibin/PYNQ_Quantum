-- ! Use standard library ieee
LIBRARY ieee;

-- ! Use logic elements
USE ieee.std_logic_1164.ALL;
-- ! Use numeric functions
USE ieee.numeric_std.ALL;

USE work.fpga_tracing_pkg.ALL;


ENTITY fpga_tracing_sample_clk IS
    PORT (
        clk          : IN  std_logic;
        iv_step      : IN  unsigned(C_DATA_WIDTH - 1 DOWNTO 0);
        o_sample_clk : OUT std_logic
        );
END fpga_tracing_sample_clk;


ARCHITECTURE rtl OF fpga_tracing_sample_clk IS
    SIGNAL
        sample_clk_i
        : std_logic := '0';
    SIGNAL
        fpga_tracing_clk_cnt               -- counter for the sample clk
        : unsigned(C_DATA_WIDTH - 1 DOWNTO 0) := (OTHERS => '0');

BEGIN
    -- This process generates a pulse at which the data should be sampled
    sample_clk_proc : PROCESS (clk)
    BEGIN
        IF rising_edge(clk) THEN
            IF (iv_step < 2) THEN
                fpga_tracing_clk_cnt <= (OTHERS => '0');
                sample_clk_i      <= '1';
            ELSE
                IF fpga_tracing_clk_cnt = 0 THEN
                    fpga_tracing_clk_cnt <= iv_step - 1;
                    sample_clk_i      <= '1';
                ELSE
                    fpga_tracing_clk_cnt <= fpga_tracing_clk_cnt - 1;
                    sample_clk_i      <= '0';
                END IF;
            END IF;
        END IF;
    END PROCESS;


    o_sample_clk <= sample_clk_i;
END rtl;
