library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;
use std.env.all;
use work.fpga_pulse_gen_pkg.all;

entity fpga_pulse_generator_v4_1_axi_tb is
end entity;

architecture sim of fpga_pulse_generator_v4_1_axi_tb is
    constant C_CLK_PERIOD : time := 10 ns;
    constant C_ADDR_WIDTH : integer := 7;

    signal clk       : std_logic := '0';
    signal resetn    : std_logic := '0';
    signal awaddr    : std_logic_vector(C_ADDR_WIDTH - 1 downto 0) := (others => '0');
    signal awvalid   : std_logic := '0';
    signal awready   : std_logic;
    signal wdata     : std_logic_vector(31 downto 0) := (others => '0');
    signal wstrb     : std_logic_vector(3 downto 0) := (others => '0');
    signal wvalid    : std_logic := '0';
    signal wready    : std_logic;
    signal bresp     : std_logic_vector(1 downto 0);
    signal bvalid    : std_logic;
    signal bready    : std_logic := '0';
    signal araddr    : std_logic_vector(C_ADDR_WIDTH - 1 downto 0) := (others => '0');
    signal arvalid   : std_logic := '0';
    signal arready   : std_logic;
    signal rdata     : std_logic_vector(31 downto 0);
    signal rresp     : std_logic_vector(1 downto 0);
    signal rvalid    : std_logic;
    signal rready    : std_logic := '0';

    signal tx_pulse, rx_pulse, ext_trigger, modulation_trigger : std_logic;
    signal config_tvalid_ch0, config_tvalid_ch1, dds_rstn      : std_logic;
    signal mux_ch, pulse_gen_led, gradient_tvalid              : std_logic;
    signal config_data_ch0, config_data_ch1 : std_logic_vector(C_DDS_CONFIG_DATA_WIDTH - 1 downto 0);
    signal gradient_tdata : std_logic_vector(6 * 12 - 1 downto 0);
begin
    clk <= not clk after C_CLK_PERIOD / 2;

    dut : entity work.fpga_pulse_generator_v1_0
        generic map (
            C_GRADIENT_DAC_WIDTH => 12,
            C_S00_AXI_DATA_WIDTH => 32,
            C_S00_AXI_ADDR_WIDTH => C_ADDR_WIDTH
        )
        port map (
            o_tx_pulse => tx_pulse,
            o_rx_pulse => rx_pulse,
            o_ext_trigger => ext_trigger,
            o_modulation_trigger => modulation_trigger,
            ov_config_dds_data_ch0 => config_data_ch0,
            o_config_tvalid_ch0 => config_tvalid_ch0,
            ov_config_dds_data_ch1 => config_data_ch1,
            o_config_tvalid_ch1 => config_tvalid_ch1,
            o_dds_rstn => dds_rstn,
            o_mux_ch => mux_ch,
            o_pulse_gen_led => pulse_gen_led,
            ov_gradient_tdata => gradient_tdata,
            o_gradient_tvalid => gradient_tvalid,
            s00_axi_aclk => clk,
            s00_axi_aresetn => resetn,
            s00_axi_awaddr => awaddr,
            s00_axi_awprot => (others => '0'),
            s00_axi_awvalid => awvalid,
            s00_axi_awready => awready,
            s00_axi_wdata => wdata,
            s00_axi_wstrb => wstrb,
            s00_axi_wvalid => wvalid,
            s00_axi_wready => wready,
            s00_axi_bresp => bresp,
            s00_axi_bvalid => bvalid,
            s00_axi_bready => bready,
            s00_axi_araddr => araddr,
            s00_axi_arprot => (others => '0'),
            s00_axi_arvalid => arvalid,
            s00_axi_arready => arready,
            s00_axi_rdata => rdata,
            s00_axi_rresp => rresp,
            s00_axi_rvalid => rvalid,
            s00_axi_rready => rready
        );

    stimulus : process
        procedure axi_write(constant byte_addr : in natural; constant value : in natural) is
        begin
            awaddr  <= std_logic_vector(to_unsigned(byte_addr, awaddr'length));
            wdata   <= std_logic_vector(to_unsigned(value, wdata'length));
            wstrb   <= (others => '1');
            awvalid <= '1';
            wvalid  <= '1';
            loop
                wait until rising_edge(clk);
                exit when awready = '1' and wready = '1';
            end loop;
            awvalid <= '0';
            wvalid  <= '0';
            bready  <= '1';
            loop
                wait until rising_edge(clk);
                exit when bvalid = '1';
            end loop;
            assert bresp = "00" report "AXI write response error" severity failure;
            bready <= '0';
        end procedure;

        procedure axi_read(constant byte_addr : in natural; constant expected : in natural) is
        begin
            araddr  <= std_logic_vector(to_unsigned(byte_addr, araddr'length));
            arvalid <= '1';
            loop
                wait until rising_edge(clk);
                exit when arready = '1';
            end loop;
            arvalid <= '0';
            rready  <= '1';
            loop
                wait until rising_edge(clk);
                exit when rvalid = '1';
            end loop;
            assert rresp = "00" report "AXI read response error" severity failure;
            assert unsigned(rdata) = to_unsigned(expected, rdata'length)
                report "AXI read data mismatch at byte address " & integer'image(byte_addr)
                severity failure;
            rready <= '0';
        end procedure;
    begin
        wait for 5 * C_CLK_PERIOD;
        wait until rising_edge(clk);
        resetn <= '1';
        wait until rising_edge(clk);

        axi_read(16#4C#, C_NR_ACTIVITY);
        axi_read(16#48#, 2 ** C_MEM_ADDR_WIDTH);

        axi_write(16#04#, 1);          -- number of sections
        axi_write(16#08#, 0);          -- write section zero
        axi_write(16#0C#, 2);          -- delay section
        axi_write(16#10#, 32);         -- delay
        axi_write(16#54#, 16#123#);    -- gradient X
        axi_write(16#58#, 16#234#);    -- gradient Y
        axi_write(16#5C#, 16#345#);    -- gradient Z
        axi_write(16#60#, 16#456#);    -- gradient X reference
        axi_write(16#64#, 16#567#);    -- gradient Y reference
        axi_write(16#68#, 16#678#);    -- gradient Z reference
        axi_write(16#7C#, C_TRIGGER_MODULATION);
        axi_write(16#6C#, 1);          -- commit staged section

        axi_write(16#70#, 0);          -- read back section zero
        axi_write(16#74#, C_X_GRADIENT);
        wait until rising_edge(clk);
        wait until rising_edge(clk);
        axi_read(16#78#, 16#123#);

        axi_write(16#74#, C_TRIGGER_MODE);
        wait until rising_edge(clk);
        wait until rising_edge(clk);
        axi_read(16#78#, C_TRIGGER_MODULATION);

        report "v4.1 compact AXI register-map test passed." severity note;
        finish;
        wait;
    end process;
end architecture;
