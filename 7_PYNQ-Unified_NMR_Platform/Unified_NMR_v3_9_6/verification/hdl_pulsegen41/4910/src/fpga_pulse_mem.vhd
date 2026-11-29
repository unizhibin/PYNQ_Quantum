----------------------------------------------------------------------------------
-- Company: universty of stuttgart (IIS)
-- Engineer: Zhibin Zhao
-- 
-- Create Date: 18.06.2022 08:59:20
-- Design Name: 
-- Module Name: fpga_pulse_mem - Behavioral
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
-- version 2.0 add gradient control
-- version 4.0 uses a deterministic current/next/next-next register buffer.
-- version 4.1 stores 15 explicit activities and narrows internal addresses.
-- The LUTRAM address is held for three clocks before a section is committed.
-- During execution only the next-next register is refilled; current and next
-- remain registered and cannot be disturbed by the asynchronous LUTRAM path.
----------------------------------------------------------------------------------

-- ! Use standard library ieee
library IEEE;

-- ! Use logic elements
USE ieee.std_logic_1164.ALL;
-- ! Use numeric functions
USE ieee.numeric_std.ALL;
USE ieee.math_real.ALL;

-- ! Use library fpga_pulse_gen_pkg
USE work.fpga_pulse_gen_pkg.ALL;

entity fpga_pulse_mem is
    PORT (
        clk        						: IN  std_logic;
        i_wr_en    						: IN  std_logic;
		iv_write_sel_section			: IN  unsigned (C_MEM_ADDR_WIDTH - 1 DOWNTO 0);
		
		iv_set_section_type				: IN  	unsigned (C_DATA_WIDTH - 1 DOWNTO 0);
		iv_set_delay					: IN  	unsigned (C_DATA_WIDTH - 1 DOWNTO 0);		
		iv_set_mux						: IN  	unsigned (C_DATA_WIDTH - 1 DOWNTO 0);
		iv_set_phase_ch0				: IN  	unsigned (C_DATA_WIDTH - 1 DOWNTO 0);
		iv_set_frequency_ch0			: IN  	unsigned (C_DATA_WIDTH - 1 DOWNTO 0);
		iv_set_phase_ch1				: IN  	unsigned (C_DATA_WIDTH - 1 DOWNTO 0);
		iv_set_frequency_ch1			: IN  	unsigned (C_DATA_WIDTH - 1 DOWNTO 0);
		iv_set_resetn_dds				: IN  	unsigned (C_DATA_WIDTH - 1 DOWNTO 0);
		iv_set_gradient_x				: IN 	unsigned(C_DATA_WIDTH - 1 DOWNTO 0);
		iv_set_gradient_y				: IN 	unsigned(C_DATA_WIDTH - 1 DOWNTO 0);
		iv_set_gradient_z				: IN 	unsigned(C_DATA_WIDTH - 1 DOWNTO 0);
		iv_set_gradient_x_ref			: IN 	unsigned(C_DATA_WIDTH - 1 DOWNTO 0);
		iv_set_gradient_y_ref			: IN 	unsigned(C_DATA_WIDTH - 1 DOWNTO 0);
		iv_set_gradient_z_ref			: IN 	unsigned(C_DATA_WIDTH - 1 DOWNTO 0);
		iv_set_trigger_mode				: IN 	unsigned(C_DATA_WIDTH - 1 DOWNTO 0);

		iv_prefetch_section_0			: IN   unsigned (C_MEM_ADDR_WIDTH - 1 DOWNTO 0);
		iv_prefetch_section_1			: IN   unsigned (C_MEM_ADDR_WIDTH - 1 DOWNTO 0);
		iv_prefetch_section_2			: IN   unsigned (C_MEM_ADDR_WIDTH - 1 DOWNTO 0);
		i_prefetch_valid_0				: IN   std_logic;
		i_prefetch_valid_1				: IN   std_logic;
		i_prefetch_valid_2				: IN   std_logic;
		i_prefetch_advance				: IN   std_logic;
		i_prefetch_enable				: IN   std_logic;
		iv_readback_sel_section			: IN   unsigned (C_MEM_ADDR_WIDTH - 1 DOWNTO 0);
		iv_readback_word_index			: IN   unsigned (C_ACTIVITY_ADDR_WIDTH - 1 DOWNTO 0);
		o_prefetch_ready				: OUT  std_logic;
		
		ov_section_type					: OUT  	unsigned (C_DATA_WIDTH - 1 DOWNTO 0);
		ov_set_delay					: OUT  	unsigned (C_DATA_WIDTH - 1 DOWNTO 0);	
		ov_set_mux						: OUT  	unsigned (C_DATA_WIDTH - 1 DOWNTO 0);
		ov_set_phase_ch0				: OUT  	unsigned (C_DATA_WIDTH - 1 DOWNTO 0);
		ov_set_frequency_ch0			: OUT  	unsigned (C_DATA_WIDTH - 1 DOWNTO 0);
		ov_set_phase_ch1				: OUT  	unsigned (C_DATA_WIDTH - 1 DOWNTO 0);
		ov_set_frequency_ch1			: OUT  	unsigned (C_DATA_WIDTH - 1 DOWNTO 0);
		ov_set_resetn_dds				: OUT  	unsigned (C_DATA_WIDTH - 1 DOWNTO 0);
		ov_set_gradient_x				: OUT  	unsigned (C_DATA_WIDTH - 1 DOWNTO 0);
		ov_set_gradient_y				: OUT  	unsigned (C_DATA_WIDTH - 1 DOWNTO 0);
		ov_set_gradient_z				: OUT  	unsigned (C_DATA_WIDTH - 1 DOWNTO 0);		
		ov_set_gradient_x_ref			: OUT  	unsigned (C_DATA_WIDTH - 1 DOWNTO 0);
		ov_set_gradient_y_ref			: OUT  	unsigned (C_DATA_WIDTH - 1 DOWNTO 0);
		ov_set_gradient_z_ref			: OUT  	unsigned (C_DATA_WIDTH - 1 DOWNTO 0);
		ov_set_trigger_mode				: OUT 	unsigned (C_DATA_WIDTH - 1 DOWNTO 0);
		ov_readback_word_data			: OUT 	std_logic_vector(C_DATA_WIDTH - 1 DOWNTO 0)
        );
end fpga_pulse_mem;

architecture Behavioral of fpga_pulse_mem is
	CONSTANT C_SECTION_WIDTH : integer := C_DATA_WIDTH * C_NR_ACTIVITY;
	CONSTANT C_SECTION_DEPTH : integer := 2**C_MEM_ADDR_WIDTH;

	SUBTYPE t_section_data IS std_logic_vector(C_SECTION_WIDTH - 1 DOWNTO 0);
	TYPE t_section_ram IS ARRAY (0 TO C_SECTION_DEPTH - 1) OF t_section_data;
	TYPE t_section_buffer IS ARRAY (0 TO C_PREFETCH_SECTIONS - 1) OF t_section_data;
	TYPE t_fetch_state IS
	(
		idle_s,
		preload_arm_s,
		preload_issue_s,
		preload_dwell_s,
		runtime_ready_s,
		runtime_arm_s,
		runtime_issue_s,
		runtime_dwell_s
	);

	FUNCTION f_init_ram
		RETURN t_section_ram
	IS
		VARIABLE v_init_data : t_section_ram;
	BEGIN
		FOR i IN 0 TO C_SECTION_DEPTH - 1 LOOP
			v_init_data(i) := (OTHERS => '0');
		END LOOP;

		RETURN v_init_data;
	END f_init_ram;

	FUNCTION f_section_index
	(
		CONSTANT section_addr : IN unsigned(C_MEM_ADDR_WIDTH - 1 DOWNTO 0)
	)
		RETURN integer
	IS
	BEGIN
		RETURN to_integer(section_addr);
	END f_section_index;

	FUNCTION f_get_word
	(
		CONSTANT section_data : IN t_section_data;
		CONSTANT word_index   : IN integer
	)
		RETURN std_logic_vector
	IS
	BEGIN
		RETURN section_data((word_index + 1) * C_DATA_WIDTH - 1 DOWNTO word_index * C_DATA_WIDTH);
	END f_get_word;

	FUNCTION f_word_index
	(
		CONSTANT word_addr : IN unsigned(C_ACTIVITY_ADDR_WIDTH - 1 DOWNTO 0)
	)
		RETURN integer
	IS
		VARIABLE v_index : integer := 0;
	BEGIN
		v_index := to_integer(word_addr);
		IF v_index >= C_NR_ACTIVITY THEN
			RETURN 0;
		END IF;

		RETURN v_index;
	END f_word_index;

	FUNCTION f_pack_section
	(
		CONSTANT section_type             : IN unsigned(C_DATA_WIDTH - 1 DOWNTO 0);
		CONSTANT delay                    : IN unsigned(C_DATA_WIDTH - 1 DOWNTO 0);
		CONSTANT mux                      : IN unsigned(C_DATA_WIDTH - 1 DOWNTO 0);
		CONSTANT phase_ch0                : IN unsigned(C_DATA_WIDTH - 1 DOWNTO 0);
		CONSTANT frequency_ch0            : IN unsigned(C_DATA_WIDTH - 1 DOWNTO 0);
		CONSTANT phase_ch1                : IN unsigned(C_DATA_WIDTH - 1 DOWNTO 0);
		CONSTANT frequency_ch1            : IN unsigned(C_DATA_WIDTH - 1 DOWNTO 0);
		CONSTANT resetn_dds               : IN unsigned(C_DATA_WIDTH - 1 DOWNTO 0);
		CONSTANT gradient_x               : IN unsigned(C_DATA_WIDTH - 1 DOWNTO 0);
		CONSTANT gradient_y               : IN unsigned(C_DATA_WIDTH - 1 DOWNTO 0);
		CONSTANT gradient_z               : IN unsigned(C_DATA_WIDTH - 1 DOWNTO 0);
		CONSTANT gradient_x_ref           : IN unsigned(C_DATA_WIDTH - 1 DOWNTO 0);
		CONSTANT gradient_y_ref           : IN unsigned(C_DATA_WIDTH - 1 DOWNTO 0);
		CONSTANT gradient_z_ref           : IN unsigned(C_DATA_WIDTH - 1 DOWNTO 0);
		CONSTANT trigger_mode             : IN unsigned(C_DATA_WIDTH - 1 DOWNTO 0)
	)
		RETURN t_section_data
	IS
		VARIABLE v_section : t_section_data := (OTHERS => '0');
	BEGIN
		v_section((C_SECTION_TYPE + 1) * C_DATA_WIDTH - 1 DOWNTO C_SECTION_TYPE * C_DATA_WIDTH) := std_logic_vector(section_type);
		v_section((C_DELAY + 1) * C_DATA_WIDTH - 1 DOWNTO C_DELAY * C_DATA_WIDTH) := std_logic_vector(delay);
		v_section((C_SET_MUX + 1) * C_DATA_WIDTH - 1 DOWNTO C_SET_MUX * C_DATA_WIDTH) := std_logic_vector(mux);
		v_section((C_PHASE_OFFSET_CH0 + 1) * C_DATA_WIDTH - 1 DOWNTO C_PHASE_OFFSET_CH0 * C_DATA_WIDTH) := std_logic_vector(phase_ch0);
		v_section((C_FREQUENCY_OFFSET_CH0 + 1) * C_DATA_WIDTH - 1 DOWNTO C_FREQUENCY_OFFSET_CH0 * C_DATA_WIDTH) := std_logic_vector(frequency_ch0);
		v_section((C_PHASE_OFFSET_CH1 + 1) * C_DATA_WIDTH - 1 DOWNTO C_PHASE_OFFSET_CH1 * C_DATA_WIDTH) := std_logic_vector(phase_ch1);
		v_section((C_FREQUENCY_OFFSET_CH1 + 1) * C_DATA_WIDTH - 1 DOWNTO C_FREQUENCY_OFFSET_CH1 * C_DATA_WIDTH) := std_logic_vector(frequency_ch1);
		v_section((C_DDS_RESETN + 1) * C_DATA_WIDTH - 1 DOWNTO C_DDS_RESETN * C_DATA_WIDTH) := std_logic_vector(resetn_dds);
		v_section((C_X_GRADIENT + 1) * C_DATA_WIDTH - 1 DOWNTO C_X_GRADIENT * C_DATA_WIDTH) := std_logic_vector(gradient_x);
		v_section((C_Y_GRADIENT + 1) * C_DATA_WIDTH - 1 DOWNTO C_Y_GRADIENT * C_DATA_WIDTH) := std_logic_vector(gradient_y);
		v_section((C_Z_GRADIENT + 1) * C_DATA_WIDTH - 1 DOWNTO C_Z_GRADIENT * C_DATA_WIDTH) := std_logic_vector(gradient_z);
		v_section((C_X_GRADIENT_REF + 1) * C_DATA_WIDTH - 1 DOWNTO C_X_GRADIENT_REF * C_DATA_WIDTH) := std_logic_vector(gradient_x_ref);
		v_section((C_Y_GRADIENT_REF + 1) * C_DATA_WIDTH - 1 DOWNTO C_Y_GRADIENT_REF * C_DATA_WIDTH) := std_logic_vector(gradient_y_ref);
		v_section((C_Z_GRADIENT_REF + 1) * C_DATA_WIDTH - 1 DOWNTO C_Z_GRADIENT_REF * C_DATA_WIDTH) := std_logic_vector(gradient_z_ref);
		v_section((C_TRIGGER_MODE + 1) * C_DATA_WIDTH - 1 DOWNTO C_TRIGGER_MODE * C_DATA_WIDTH) := std_logic_vector(trigger_mode);

		RETURN v_section;
	END f_pack_section;

	SIGNAL ram : t_section_ram := f_init_ram;
	ATTRIBUTE ram_style : string;
	ATTRIBUTE ram_style OF ram : SIGNAL IS "distributed";

	SIGNAL section_buffer : t_section_buffer := (OTHERS => (OTHERS => '0'));
	ATTRIBUTE ram_style OF section_buffer : SIGNAL IS "registers";

	SIGNAL fetch_state    : t_fetch_state := idle_s;
	SIGNAL preload_slot   : integer RANGE 0 TO C_PREFETCH_SECTIONS - 1 := 0;
	SIGNAL fetch_addr_q   : unsigned(C_MEM_ADDR_WIDTH - 1 DOWNTO 0) := (OTHERS => '0');
	SIGNAL fetch_valid_q  : std_logic := '0';
	SIGNAL fetch_count    : integer RANGE 0 TO C_PREFETCH_DWELL_CLOCKS - 1 := 0;
	SIGNAL fetch_data     : t_section_data := (OTHERS => '0');
	SIGNAL section_out    : t_section_data := (OTHERS => '0');
	SIGNAL readback_word_data : std_logic_vector(C_DATA_WIDTH - 1 DOWNTO 0) := (OTHERS => '0');
	SIGNAL prefetch_ready : std_logic := '0';

BEGIN
	ASSERT C_PREFETCH_SECTIONS = 3
		REPORT "fpga_pulse_mem v4.1 requires a fixed three-section look-ahead buffer."
		SEVERITY failure;

	-- Distributed RAM is read continuously. fetch_addr_q changes only in an
	-- arm state and is then held unchanged for C_PREFETCH_DWELL_CLOCKS complete
	-- clocks. Only the final, settled value is committed to a section register.
	fetch_data <= ram(f_section_index(fetch_addr_q));
	section_out <= section_buffer(0);

    proc_ram : PROCESS (clk)
    BEGIN
        IF rising_edge(clk) THEN
			readback_word_data <= f_get_word
			(
				ram(f_section_index(iv_readback_sel_section)),
				f_word_index(iv_readback_word_index)
			);

			IF (i_wr_en = '1') THEN
                ram(f_section_index(iv_write_sel_section)) <= f_pack_section
				(
					iv_set_section_type,
					iv_set_delay,
					iv_set_mux,
					iv_set_phase_ch0,
					iv_set_frequency_ch0,
					iv_set_phase_ch1,
					iv_set_frequency_ch1,
					iv_set_resetn_dds,
					iv_set_gradient_x,
					iv_set_gradient_y,
					iv_set_gradient_z,
					iv_set_gradient_x_ref,
					iv_set_gradient_y_ref,
					iv_set_gradient_z_ref,
					iv_set_trigger_mode
				);
				section_buffer <= (OTHERS => (OTHERS => '0'));
				fetch_state    <= idle_s;
				prefetch_ready <= '0';
				preload_slot   <= 0;
				fetch_count    <= 0;
				fetch_valid_q  <= '0';
			ELSIF i_prefetch_enable = '0' THEN
				section_buffer <= (OTHERS => (OTHERS => '0'));
				fetch_state    <= idle_s;
				prefetch_ready <= '0';
				preload_slot   <= 0;
				fetch_count    <= 0;
				fetch_valid_q  <= '0';
			ELSE
				CASE fetch_state IS
					WHEN idle_s =>
						preload_slot   <= 0;
						prefetch_ready <= '0';
						fetch_state    <= preload_arm_s;

					WHEN preload_arm_s =>
						fetch_count <= 0;
						CASE preload_slot IS
							WHEN 0 =>
								fetch_addr_q <= iv_prefetch_section_0;
								fetch_valid_q <= i_prefetch_valid_0;

							WHEN 1 =>
								fetch_addr_q <= iv_prefetch_section_1;
								fetch_valid_q <= i_prefetch_valid_1;

							WHEN OTHERS =>
								fetch_addr_q <= iv_prefetch_section_2;
								fetch_valid_q <= i_prefetch_valid_2;
						END CASE;
						fetch_state <= preload_issue_s;

					WHEN preload_issue_s =>
						IF fetch_valid_q = '1' THEN
							fetch_count <= 1;
							fetch_state <= preload_dwell_s;
						ELSE
							section_buffer(preload_slot) <= (OTHERS => '0');
							IF preload_slot = C_PREFETCH_SECTIONS - 1 THEN
								prefetch_ready <= '1';
								fetch_state <= runtime_ready_s;
							ELSE
								preload_slot <= preload_slot + 1;
								fetch_state <= preload_arm_s;
							END IF;
						END IF;

					WHEN preload_dwell_s =>
						IF fetch_count = C_PREFETCH_DWELL_CLOCKS - 1 THEN
							section_buffer(preload_slot) <= fetch_data;
							IF preload_slot = C_PREFETCH_SECTIONS - 1 THEN
								prefetch_ready <= '1';
								fetch_state <= runtime_ready_s;
							ELSE
								preload_slot <= preload_slot + 1;
								fetch_state <= preload_arm_s;
							END IF;
						ELSE
							fetch_count <= fetch_count + 1;
						END IF;

					WHEN runtime_ready_s =>
						prefetch_ready <= '1';
						IF i_prefetch_advance = '1' THEN
							section_buffer(0) <= section_buffer(1);
							section_buffer(1) <= section_buffer(2);
							section_buffer(2) <= (OTHERS => '0');
							prefetch_ready <= '0';
							fetch_state <= runtime_arm_s;
						END IF;

					WHEN runtime_arm_s =>
						fetch_count <= 0;
						fetch_addr_q <= iv_prefetch_section_2;
						fetch_valid_q <= i_prefetch_valid_2;
						fetch_state <= runtime_issue_s;

					WHEN runtime_issue_s =>
						IF fetch_valid_q = '1' THEN
							fetch_count <= 1;
							fetch_state <= runtime_dwell_s;
						ELSE
							section_buffer(2) <= (OTHERS => '0');
							prefetch_ready <= '1';
							fetch_state <= runtime_ready_s;
						END IF;

					WHEN runtime_dwell_s =>
						ASSERT i_prefetch_advance = '0'
							REPORT "Section advanced before the three-clock next-next fetch completed."
							SEVERITY failure;

						IF fetch_count = C_PREFETCH_DWELL_CLOCKS - 1 THEN
							section_buffer(2) <= fetch_data;
							prefetch_ready <= '1';
							fetch_state <= runtime_ready_s;
						ELSE
							fetch_count <= fetch_count + 1;
						END IF;
				END CASE;
			END IF;
	   END IF;
    END PROCESS;

	o_prefetch_ready				<= prefetch_ready;
	ov_section_type					<= unsigned(f_get_word(section_out, C_SECTION_TYPE));
	ov_set_delay					<= unsigned(f_get_word(section_out, C_DELAY));
	ov_set_mux						<= unsigned(f_get_word(section_out, C_SET_MUX));
	ov_set_phase_ch0				<= unsigned(f_get_word(section_out, C_PHASE_OFFSET_CH0));
	ov_set_frequency_ch0			<= unsigned(f_get_word(section_out, C_FREQUENCY_OFFSET_CH0));
	ov_set_phase_ch1				<= unsigned(f_get_word(section_out, C_PHASE_OFFSET_CH1));
	ov_set_frequency_ch1			<= unsigned(f_get_word(section_out, C_FREQUENCY_OFFSET_CH1));
	ov_set_resetn_dds				<= unsigned(f_get_word(section_out, C_DDS_RESETN));
	ov_set_gradient_x				<= unsigned(f_get_word(section_out, C_X_GRADIENT));
	ov_set_gradient_y				<= unsigned(f_get_word(section_out, C_Y_GRADIENT));
	ov_set_gradient_z				<= unsigned(f_get_word(section_out, C_Z_GRADIENT));
	ov_set_gradient_x_ref			<= unsigned(f_get_word(section_out, C_X_GRADIENT_REF));
	ov_set_gradient_y_ref			<= unsigned(f_get_word(section_out, C_Y_GRADIENT_REF));
	ov_set_gradient_z_ref			<= unsigned(f_get_word(section_out, C_Z_GRADIENT_REF));
	ov_set_trigger_mode				<= unsigned(f_get_word(section_out, C_TRIGGER_MODE));
	ov_readback_word_data			<= readback_word_data;
	end Behavioral;
