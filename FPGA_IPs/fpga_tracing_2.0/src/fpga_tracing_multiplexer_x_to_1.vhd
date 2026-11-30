-- ! Use standard library ieee
LIBRARY ieee;
-- ! Use logic elements
USE ieee.std_logic_1164.ALL;
USE ieee.numeric_std.ALL;

USE work.fpga_tracing_pkg.ALL;


ENTITY fpga_tracing_multiplexer_x_to_1 IS
    GENERIC (
        G_NR_CHANNELS    : integer;     -- number of input signals
        G_CTRL_MUX_WIDTH : integer
        );
    PORT (
        iv_ctrl_mux : IN  unsigned(G_CTRL_MUX_WIDTH - 1 DOWNTO 0);  -- select which signal from input should be switched to mux_out
        iv_mux_data : IN  t_tracing_analog_data_signals(G_NR_CHANNELS - 1 DOWNTO 0);  -- array of input signals for switch
        ov_mux_data : OUT t_tracing_analog_data(C_DATA_WIDTH-1 DOWNTO 0)  -- muxed output signal
        );

END ENTITY;


ARCHITECTURE rtl OF fpga_tracing_multiplexer_x_to_1 IS

BEGIN
    -- check for simulation
    -- pragma translate_off
    prcs_mux : PROCESS (iv_ctrl_mux, iv_mux_data)
    BEGIN
        ASSERT to_integer(iv_ctrl_mux) < iv_mux_data'length
            REPORT "Control signal pointed to non-existing element."
            SEVERITY error;
    END PROCESS prcs_mux;
    -- pragma translate_on

    ov_mux_data <= iv_mux_data(to_integer(iv_ctrl_mux));


END ARCHITECTURE;
