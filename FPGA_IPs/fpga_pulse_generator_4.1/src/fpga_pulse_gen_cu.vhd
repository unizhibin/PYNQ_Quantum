----------------------------------------------------------------------------------
-- Company: universty of stuttgart (IIS)
-- Engineer: Zhibin Zhao
-- 
-- Create Date: 2022/05/28 15:02:47
-- Design Name: 
-- Module Name: fpga_pulse_gen_cu - Behavioral
-- Project Name: NMR EPR pulse generator 
-- Target Devices: 
-- Tool Versions: 2019.1 vivado
-- Description:
-- 
-- Dependencies: 
-- 
-- Revision:
-- Revision 0.01 - File Created
-- Additional Comments:
-- v_1.0 change the frequency and phase for xilinx dds
-- section type 
-- 0: Tx
-- 1: Rx
-- 2: Delay
-- gradient control risko@! BRAM

-- v2.1 
-- Engineer: Yitian Chen
-- Date: 2025/12/28 
-- Description:
-- 1. Fixed repetition state machine to ensure no pulse is skipped during last cycle.
-- Revision v2.1.1
-- Date: 2025/01/06
-- Description: 
-- 1. Spotted a bug: gradient is not working during cycle, Gradient_T_valid keeps low.
-- 2. Restored the logic structure of previous CU version. Only modified the condition checking 
--    before it exit to the last_s state.
-- 3. Effect: it seems to perform ideally during simulation. 
-- Revision v4.0
-- 1. Section fields are supplied by the registered three-section cache.
-- 2. Added external and modulation trigger decoding from trigger_mode.
-- Revision v4.1
-- 1. Removed gradient-sweep arithmetic; gradients are explicit section fields.
-- 2. Kept two output register stages for deterministic, short CU timing paths.
----------------------------------------------------------------------------------


-- ! Use standard library ieee
library IEEE;

-- ! Use logic elements
USE ieee.std_logic_1164.ALL;
-- ! Use numeric functions
USE ieee.numeric_std.ALL;

-- ! Use library fpga_pulse_gen_pkg
USE work.fpga_pulse_gen_pkg.ALL;


entity fpga_pulse_gen_cu is
    Port 
	(
--		axi clock	
		clk 								: IN  std_logic;
--		tx pulse		
		o_tx_pulse							: OUT std_logic; 	
--		rx pulse		
		o_rx_pulse							: OUT std_logic;
		o_ext_trigger						: OUT std_logic;
		o_modulation_trigger				: OUT std_logic;
--		config data for axis stream interface for dds channel 0		
		ov_config_dds_data_ch0				: OUT std_logic_vector(C_DDS_CONFIG_DATA_WIDTH - 1 DOWNTO 0); -- DDS config data output
--		valid signal to axis stream interface for dds channel 0			
		o_config_tvalid_ch0					: OUT std_logic; 	
--		config data for axis stream interface for dds channel 1
		ov_config_dds_data_ch1				: OUT std_logic_vector(C_DDS_CONFIG_DATA_WIDTH - 1 DOWNTO 0); -- DDS config data output	
--		valid signal to axis stream interface for dds channel 1	
		o_config_tvalid_ch1					: OUT std_logic;	
--		mux control signal to select the dds output 
		o_mux_ch							: OUT std_logic;
--		register interface user block rising_edge enable	
		i_en								: IN  std_logic;
-- 		memory enable if high write data		
		o_mem_wr_en							: OUT std_logic;		
--		total number of sections for the experiment 		
		iv_set_nr_sections					: IN  unsigned(C_DATA_WIDTH - 1 DOWNTO 0); -- set number of sections	
		ov_prefetch_section_0				: OUT unsigned(C_MEM_ADDR_WIDTH - 1 DOWNTO 0);
		ov_prefetch_section_1				: OUT unsigned(C_MEM_ADDR_WIDTH - 1 DOWNTO 0);
		ov_prefetch_section_2				: OUT unsigned(C_MEM_ADDR_WIDTH - 1 DOWNTO 0);
		o_prefetch_valid_0					: OUT std_logic;
		o_prefetch_valid_1					: OUT std_logic;
		o_prefetch_valid_2					: OUT std_logic;
		o_prefetch_advance					: OUT std_logic;
		i_prefetch_ready					: IN  std_logic;
--		restn by the configuration state reset the counters		
		o_rstn								: OUT std_logic; 	
--		chose the sections type 0 TX 1 RX 2 delay		
		iv_section_type						: IN unsigned(C_DATA_WIDTH - 1 DOWNTO 0); 	
--		the duration for delay section (by the delay section, the phase and frequency can be configed)		
		iv_set_delay						: IN unsigned(C_DATA_WIDTH - 1 DOWNTO 0);
--		the lsb control the mux 
		iv_set_mux							: IN unsigned(C_DATA_WIDTH - 1 DOWNTO 0);
--		the data for phase channel 0		
		iv_set_phase_ch0					: IN unsigned(C_DATA_WIDTH - 1 DOWNTO 0);
--		the data for frequency channel 0		
		iv_set_frequency_ch0				: IN unsigned(C_DATA_WIDTH - 1 DOWNTO 0);
-- 		the data for phase channel 1		
		iv_set_phase_ch1					: IN unsigned(C_DATA_WIDTH - 1 DOWNTO 0);
--		the data for frequency channel 1		
		iv_set_frequency_ch1				: IN unsigned(C_DATA_WIDTH - 1 DOWNTO 0);
-- 		user control resetn from register interface
		iv_set_resetn_dds					: IN unsigned(C_DATA_WIDTH - 1 DOWNTO 0);
		iv_set_trigger_mode					: IN unsigned(C_DATA_WIDTH - 1 DOWNTO 0);
		
		o_dds_rstn							: OUT std_logic;
-- 		counters control 
--		timer pulse load enable <pulse>	
		o_timer_load_en						: OUT std_logic;
		o_timer_en							: OUT std_logic;
--		timer data
		i_timer_pre_done					: IN  std_logic;	
		ov_timer_data						: OUT unsigned(C_DATA_WIDTH - 1 DOWNTO 0);		
--		timer done		
		i_timer_done						: IN  std_logic;
--		cycling repetition enable <pulse>		
		o_cycle_repetition_en				: OUT std_logic;
		o_cycle_repetition_load_en			: OUT std_logic;	

		i_cycle_repetition_done				: IN  std_logic;
		o_experiment_repetition_en			: OUT std_logic;
		o_experiment_repetition_load_en		: OUT std_logic;
		iv_experiment_last_nr				: IN unsigned(C_DATA_WIDTH - 1 DOWNTO 0);	
		-- repetition contol
		iv_set_start_repeat_pointer			: IN unsigned(C_DATA_WIDTH - 1 DOWNTO 0);
		iv_set_end_repeat_pointer 			: IN unsigned(C_DATA_WIDTH - 1 DOWNTO 0);
		i_pre_cycle_repetition_done			: IN  std_logic;
		o_busy								: OUT std_logic;
		o_data_ready						: OUT std_logic;
		-- Explicit per-section gradient control
		iv_set_gradient_x					: IN unsigned(C_DATA_WIDTH - 1 DOWNTO 0);
		iv_set_gradient_y					: IN unsigned(C_DATA_WIDTH - 1 DOWNTO 0);
		iv_set_gradient_z					: IN unsigned(C_DATA_WIDTH - 1 DOWNTO 0);
		iv_set_gradient_x_ref				: IN unsigned(C_DATA_WIDTH - 1 DOWNTO 0);
		iv_set_gradient_y_ref				: IN unsigned(C_DATA_WIDTH - 1 DOWNTO 0);
		iv_set_gradient_z_ref				: IN unsigned(C_DATA_WIDTH - 1 DOWNTO 0);
		ov_set_gradient_x					: OUT std_logic_vector(C_DATA_WIDTH - 1 DOWNTO 0);
		ov_set_gradient_y					: OUT std_logic_vector(C_DATA_WIDTH - 1 DOWNTO 0);
		ov_set_gradient_z					: OUT std_logic_vector(C_DATA_WIDTH - 1 DOWNTO 0);
		ov_set_gradient_x_ref				: OUT std_logic_vector(C_DATA_WIDTH - 1 DOWNTO 0);
		ov_set_gradient_y_ref				: OUT std_logic_vector(C_DATA_WIDTH - 1 DOWNTO 0);
		ov_set_gradient_z_ref				: OUT std_logic_vector(C_DATA_WIDTH - 1 DOWNTO 0);
		o_gradient_tvalid					: OUT std_logic
	);
end fpga_pulse_gen_cu;

architecture Behavioral of fpga_pulse_gen_cu is
	
	TYPE state_t IS
	(
		conf_s,
		preload_s,
		pre_repetition_s,
		repetition_s,
		last_s
	);

	SUBTYPE t_section_index IS integer RANGE 0 TO C_SECTION_DEPTH - 1;
	SUBTYPE t_section_count IS integer RANGE 0 TO C_SECTION_DEPTH;

	TYPE t_prefetch_prediction IS RECORD
		section_index : t_section_index;
		next_state    : state_t;
		valid         : boolean;
	END RECORD;

	FUNCTION f_predict_next_section
	(
		CONSTANT current_section       : IN t_section_index;
		CONSTANT number_sections       : IN t_section_count;
		CONSTANT start_repeat_section  : IN t_section_index;
		CONSTANT end_repeat_section    : IN t_section_index;
		CONSTANT current_state         : IN state_t;
		CONSTANT final_repeat_cycle    : IN boolean;
		CONSTANT final_experiment      : IN boolean
	)
		RETURN t_prefetch_prediction
	IS
		VARIABLE v_result : t_prefetch_prediction;
	BEGIN
		v_result.section_index := 0;
		v_result.next_state    := current_state;
		v_result.valid         := false;

		IF (number_sections <= 0) OR (current_section >= number_sections) THEN
			RETURN v_result;
		END IF;

		CASE current_state IS
			WHEN conf_s | preload_s =>
				IF current_section < number_sections - 1 THEN
					v_result.section_index := current_section + 1;
					v_result.valid := true;
				END IF;

			WHEN pre_repetition_s =>
				IF current_section < number_sections - 1 THEN
					v_result.section_index := current_section + 1;
					v_result.valid := true;
					IF v_result.section_index >= start_repeat_section THEN
						v_result.next_state := repetition_s;
					END IF;
				END IF;

			WHEN repetition_s =>
				IF (current_section < end_repeat_section) AND
				   (current_section < number_sections - 1) THEN
					v_result.section_index := current_section + 1;
					v_result.valid := true;
				ELSIF NOT final_repeat_cycle THEN
					v_result.section_index := start_repeat_section;
					v_result.valid := true;
				ELSIF current_section < number_sections - 1 THEN
					v_result.section_index := current_section + 1;
					v_result.next_state := last_s;
					v_result.valid := true;
				ELSIF NOT final_experiment THEN
					v_result.section_index := 0;
					IF start_repeat_section <= 0 THEN
						v_result.next_state := repetition_s;
					ELSE
						v_result.next_state := pre_repetition_s;
					END IF;
					v_result.valid := true;
				END IF;

			WHEN last_s =>
				IF current_section < number_sections - 1 THEN
					v_result.section_index := current_section + 1;
					v_result.valid := true;
				ELSIF NOT final_experiment THEN
					v_result.section_index := 0;
					IF start_repeat_section <= 0 THEN
						v_result.next_state := repetition_s;
					ELSE
						v_result.next_state := pre_repetition_s;
					END IF;
					v_result.valid := true;
				END IF;
		END CASE;

		RETURN v_result;
	END f_predict_next_section;
	
	SIGNAL
	state
	: state_t := conf_s; -- config state
	
	SIGNAL

	resetn_dds,
	section_type,
	trigger_mode
	:unsigned(C_DATA_WIDTH - 1 DOWNTO 0):= (others => '0');
	SIGNAL d1_resetn_dds : std_logic := '0';
	
	SIGNAL
	frequency_ch0,
	frequency_ch1,	
	phase_ch0,
	phase_ch1
	:std_logic_vector(C_DATA_WIDTH - 1 DOWNTO 0):= (others => '0'); 

	SIGNAL
	config_dds_data_ch0,
	config_dds_data_ch1				
	:std_logic_vector(C_DDS_CONFIG_DATA_WIDTH - 1 DOWNTO 0):= (others => '0'); 
		
	SIGNAL nr_sections : t_section_count := 0;
	SIGNAL start_repeat_pointer,
	       end_repeat_pointer,
	       sel_section : t_section_index := 0;

	SIGNAL
	prefetch_section_0,
	prefetch_section_1,
	prefetch_section_2
	: unsigned(C_MEM_ADDR_WIDTH - 1 DOWNTO 0) := (others => '0');

	SIGNAL prefetch_valid_0,
	       prefetch_valid_1,
	       prefetch_valid_2
	: std_logic := '0';
	
	SIGNAL
	d1_set_gradient_x,
	d2_set_gradient_x,
	d1_set_gradient_y,
	d2_set_gradient_y,
	d1_set_gradient_z,
	d2_set_gradient_z,
	d1_set_gradient_x_ref,
	d2_set_gradient_x_ref,
	d1_set_gradient_y_ref,
	d2_set_gradient_y_ref,
	d1_set_gradient_z_ref,
	d2_set_gradient_z_ref
	: std_logic_vector(C_DATA_WIDTH - 1 DOWNTO 0):= (others => '0'); 
	
	SIGNAL
	tx_pulse,
	rx_pulse,
	ext_trigger,
	modulation_trigger,
	config_tvalid_ch0,
	config_tvalid_ch1,
	gradient_tvalid,
	d1_config_tvalid_ch0,
	d1_config_tvalid_ch1,
	d1_gradient_tvalid,	
	mem_wr_en,
	d1_mux_ch,
	mux_ch,
	d1_en,
	busy_i,
	data_ready_i
	: std_logic := '0';
	

begin

--  the state machine process

	prefetch_proc: PROCESS
	(
		state,
		sel_section,
		nr_sections,
		start_repeat_pointer,
		end_repeat_pointer,
		i_pre_cycle_repetition_done,
		iv_experiment_last_nr
	)
		VARIABLE v_prediction_1 : t_prefetch_prediction;
		VARIABLE v_prediction_2 : t_prefetch_prediction;
		VARIABLE v_current_valid : boolean;
		VARIABLE v_final_cycle   : boolean;
		VARIABLE v_final_exp     : boolean;
	BEGIN
		v_current_valid := (nr_sections > 0) AND
		                   (sel_section >= 0) AND
		                   (sel_section < nr_sections);
		v_final_cycle := (i_pre_cycle_repetition_done = '1');
		v_final_exp   := (iv_experiment_last_nr = 0);

		v_prediction_1 := f_predict_next_section
		(
			sel_section,
			nr_sections,
			start_repeat_pointer,
			end_repeat_pointer,
			state,
			v_final_cycle,
			v_final_exp
		);

		v_prediction_2 := f_predict_next_section
		(
			v_prediction_1.section_index,
			nr_sections,
			start_repeat_pointer,
			end_repeat_pointer,
			v_prediction_1.next_state,
			v_final_cycle,
			v_final_exp
		);

		prefetch_section_0 <= to_unsigned(sel_section, prefetch_section_0'length)
		                      WHEN v_current_valid ELSE (OTHERS => '0');
		prefetch_section_1 <= to_unsigned(v_prediction_1.section_index, prefetch_section_1'length)
		                      WHEN v_prediction_1.valid ELSE (OTHERS => '0');
		prefetch_section_2 <= to_unsigned(v_prediction_2.section_index, prefetch_section_2'length)
		                      WHEN v_prediction_1.valid AND v_prediction_2.valid ELSE (OTHERS => '0');

		IF v_current_valid THEN
			prefetch_valid_0 <= '1';
		ELSE
			prefetch_valid_0 <= '0';
		END IF;

		IF v_prediction_1.valid THEN
			prefetch_valid_1 <= '1';
		ELSE
			prefetch_valid_1 <= '0';
		END IF;

		IF v_prediction_1.valid AND v_prediction_2.valid THEN
			prefetch_valid_2 <= '1';
		ELSE
			prefetch_valid_2 <= '0';
		END IF;
	END PROCESS;

	o_prefetch_advance <= '1' WHEN
		(i_en = '1') AND
		(i_timer_pre_done = '1') AND
		((state = pre_repetition_s) OR (state = repetition_s) OR (state = last_s))
		ELSE '0';


	o_cycle_repetition_en 		<= '1' WHEN (state = repetition_s) AND
										   (i_timer_pre_done = '1') AND
										   (i_en = '1') AND
										   (sel_section = end_repeat_pointer) ELSE '0';

	o_experiment_repetition_en 	<= '1' WHEN (sel_section = nr_sections - 1) AND 
										   (i_timer_done = '1') AND
								           (i_cycle_repetition_done = '1' ) AND (i_en = '1') ELSE '0';
	
	ov_timer_data 						<= iv_set_delay;
	
	ctrl_proc : PROCESS (clk)
	BEGIN
		IF (rising_edge(clk)) THEN
			d1_en 								<= i_en;		
			d1_resetn_dds 						<= resetn_dds(0);	
			d1_mux_ch							<= mux_ch;
			o_cycle_repetition_load_en 			<= '0';
			o_experiment_repetition_load_en 	<= '0';	
			config_tvalid_ch0 					<= '0';
			config_tvalid_ch1 					<= '0';
			gradient_tvalid						<= '0';			
			d1_config_tvalid_ch0 				<= config_tvalid_ch0;			
			d1_config_tvalid_ch1 				<= config_tvalid_ch1;
			d1_gradient_tvalid					<= gradient_tvalid;
			section_type 						<= iv_section_type;
			trigger_mode						<= iv_set_trigger_mode;
			o_timer_load_en 					<= '0';
			
			IF (i_en = '0')THEN
				state 			<= conf_s;			
				o_timer_en 		<= '0';				
				mem_wr_en  		<= '1';
				o_rstn 			<= '0';	
				resetn_dds(0) 	<= '0';
				
			ELSE
				mem_wr_en		<= '0';
				o_rstn 			<= '1';
				
				CASE(state) IS
				
					WHEN conf_s =>
						o_timer_en 				<= '0';	
						sel_section		 	 	<= 0;						
						o_busy				 	<= '0';
						o_data_ready			<= '0';
						resetn_dds(0) 		 	<= '0';							
						mux_ch	 			 	<= '0';							
						IF d1_en = '0' AND i_en = '1' THEN 
						--  preload the first section window by rising edge the i_en
							o_timer_load_en 				<= '0';							
							state 							<=  preload_s ;
							o_cycle_repetition_load_en 		<= '1';
							o_experiment_repetition_load_en <= '1';
							IF iv_set_nr_sections > to_unsigned(C_SECTION_DEPTH, iv_set_nr_sections'length) THEN
								nr_sections <= C_SECTION_DEPTH;
							ELSE
								nr_sections <= to_integer(iv_set_nr_sections(C_MEM_ADDR_WIDTH DOWNTO 0));
							END IF;
							start_repeat_pointer <= to_integer(iv_set_start_repeat_pointer(C_MEM_ADDR_WIDTH - 1 DOWNTO 0));
							end_repeat_pointer <= to_integer(iv_set_end_repeat_pointer(C_MEM_ADDR_WIDTH - 1 DOWNTO 0));
							resetn_dds						<= iv_set_resetn_dds;						
						ELSE
								state <=  conf_s ;
						END IF;

					WHEN preload_s =>
							o_timer_en 		<= '0';
							o_busy			<= '1';
							o_data_ready	<= '0';
							sel_section		<= 0;

							IF i_prefetch_ready = '1' THEN
								o_timer_load_en <= '1';
								IF start_repeat_pointer <= 0 THEN
									state 		<= repetition_s;
								ELSE
									state 		<= pre_repetition_s;
								END IF;
							ELSE
								o_timer_load_en <= '0';
								state 			<= preload_s;
							END IF;
						
					WHEN pre_repetition_s =>
							
							o_timer_en <= '1';	
							
							IF i_timer_pre_done = '1' THEN
								sel_section 				<= sel_section + 1;
								o_timer_load_en 			<= '1';
								IF (sel_section < start_repeat_pointer - 1) THEN
									state 					<= pre_repetition_s;
								ELSE
									state 					<= repetition_s;
								END IF;
							ELSE
								sel_section 				<= sel_section;
								o_timer_load_en 			<= '0';
								state 						<= pre_repetition_s;
							END IF;
							IF i_timer_done = '1'  THEN

									mux_ch	 					<= iv_set_mux(0);							
									resetn_dds					<= iv_set_resetn_dds;								
									config_tvalid_ch0 			<= '1';
									config_tvalid_ch1 			<= '1';														
									gradient_tvalid				<= '1';
							END IF;
							
					WHEN repetition_s =>

						o_timer_en <= '1';

						IF i_timer_pre_done = '1' THEN
							o_timer_load_en <= '1';
							IF sel_section < end_repeat_pointer THEN
								sel_section <= sel_section + 1;
								state       <= repetition_s;
							ELSIF i_pre_cycle_repetition_done = '1' THEN
								sel_section <= end_repeat_pointer + 1;
								state       <= last_s;
							ELSE
								sel_section <= start_repeat_pointer;
								state       <= repetition_s;
							END IF;
						ELSE
							o_timer_load_en <= '0';
							sel_section <= sel_section;
							state       <= repetition_s;
						END IF;

						-- This part was fixed.
						IF i_timer_done = '1' THEN
							mux_ch                          <= iv_set_mux(0);                            
							resetn_dds                      <= iv_set_resetn_dds;                            
							config_tvalid_ch0               <= '1';
							config_tvalid_ch1               <= '1';
							gradient_tvalid                 <= '1';
						END IF;


					WHEN last_s =>	
						
						o_timer_en <= '1';
							--Output signal
						IF i_timer_done = '1' THEN
							mux_ch	 						<= iv_set_mux(0);							
							resetn_dds						<= iv_set_resetn_dds;							
							config_tvalid_ch0 				<= '1';
							config_tvalid_ch1 				<= '1';
							gradient_tvalid					<= '1';
						END IF;
							
						IF i_timer_pre_done = '1' THEN
								
							IF (sel_section < nr_sections - 1) THEN
								sel_section 	<= sel_section + 1;
								state 			<= last_s;
							ELSE
								IF iv_experiment_last_nr < 1 AND (sel_section = nr_sections - 1) AND (i_cycle_repetition_done = '1' ) THEN
									state <= conf_s;
									o_timer_en <= '0';
									sel_section <= 0;
									resetn_dds(0) <= '0';
									d1_resetn_dds <= '0';
								ELSE
									o_cycle_repetition_load_en <= '1';		
									sel_section <= 0;
									state <= pre_repetition_s;
								END IF;
							END IF; 	
						ELSE							
									state 		<= last_s;	
						END IF;
				END CASE;
			END IF;
		END IF;
	END PROCESS;

-- load the data	
	reload_timer_proc: PROCESS(clk)
	BEGIN
		IF rising_edge(clk) THEN			
			phase_ch0 						<= std_logic_vector(iv_set_phase_ch0);
			phase_ch1 						<= std_logic_vector(iv_set_phase_ch1);
			frequency_ch0 					<= std_logic_vector(iv_set_frequency_ch0);
			frequency_ch1 					<= std_logic_vector(iv_set_frequency_ch1);
			config_dds_data_ch0				<= phase_ch0 & frequency_ch0;
			config_dds_data_ch1				<= phase_ch1 & frequency_ch1;
		END IF;
	END PROCESS;

-- load the data for dds	
	reload_dds_proc: PROCESS(clk)
	BEGIN
		IF rising_edge(clk) THEN
			tx_pulse <= '0';
			rx_pulse <= '0';
			ext_trigger <= '0';
			modulation_trigger <= '0';
			-- Output activity is valid only after the initial three-section cache
			-- preload has completed and the registered CU state has entered an
			-- execution state.  Do not use i_prefetch_ready here: it intentionally
			-- drops during a runtime look-ahead refill while sections 0 and 1 remain
			-- valid and active.
			IF (i_en = '1') AND
			   ((state = pre_repetition_s) OR
			    (state = repetition_s) OR
			    (state = last_s)) THEN
			
				CASE(to_integer(section_type)) IS
					WHEN C_STYPE_TX =>
					
						tx_pulse <= '1';
						rx_pulse <= '0';
						
					WHEN C_STYPE_RX =>
					
						tx_pulse <= '0';					
						rx_pulse <= '1';
						
					WHEN OTHERS =>
						tx_pulse <= '0';
						rx_pulse <= '0';
				END CASE;

				CASE(to_integer(trigger_mode)) IS
					WHEN C_TRIGGER_EXTERNAL =>
						ext_trigger <= '1';
						modulation_trigger <= '0';

					WHEN C_TRIGGER_MODULATION =>
						ext_trigger <= '0';
						modulation_trigger <= '1';

					WHEN C_TRIGGER_BOTH =>
						ext_trigger <= '1';
						modulation_trigger <= '1';

					WHEN OTHERS =>
						ext_trigger <= '0';
						modulation_trigger <= '0';
				END CASE;
			ELSE
				tx_pulse <= '0';
				rx_pulse <= '0';
				ext_trigger <= '0';
				modulation_trigger <= '0';
			END IF;	
		END IF;
	END PROCESS;

-- OUTPUT

	-- Explicit per-section gradient values.
	-- Two registered stages preserve the established output/valid alignment while
	-- keeping the datapath to a direct section-value transfer.
	Gradient_value_delay: process(clk)
	BEGIN
		IF rising_edge (clk) THEN
			d1_set_gradient_x <= std_logic_vector(iv_set_gradient_x);
			d2_set_gradient_x <= d1_set_gradient_x;
			d1_set_gradient_y <= std_logic_vector(iv_set_gradient_y);
			d2_set_gradient_y <= d1_set_gradient_y;
			d1_set_gradient_z <= std_logic_vector(iv_set_gradient_z);
			d2_set_gradient_z <= d1_set_gradient_z;
			d1_set_gradient_x_ref <= std_logic_vector(iv_set_gradient_x_ref);
			d2_set_gradient_x_ref <= d1_set_gradient_x_ref;
			d1_set_gradient_y_ref <= std_logic_vector(iv_set_gradient_y_ref);
			d2_set_gradient_y_ref <= d1_set_gradient_y_ref;
			d1_set_gradient_z_ref <= std_logic_vector(iv_set_gradient_z_ref);
			d2_set_gradient_z_ref <= d1_set_gradient_z_ref;
		END IF;
	END PROCESS;



-- DDS
	o_tx_pulse					<=	tx_pulse;	
	o_rx_pulse					<=	rx_pulse;
	o_ext_trigger				<= ext_trigger;
	o_modulation_trigger		<= modulation_trigger;
	o_config_tvalid_ch0		 	<= 	d1_config_tvalid_ch0;
	o_config_tvalid_ch1 		<= 	d1_config_tvalid_ch1;
	ov_config_dds_data_ch0		<=  config_dds_data_ch0;
	ov_config_dds_data_ch1		<=  config_dds_data_ch1;
	o_dds_rstn					<= d1_resetn_dds;
	o_mux_ch					<=  d1_mux_ch;
	o_mem_wr_en					<= 	mem_wr_en;
	ov_prefetch_section_0		<=  prefetch_section_0;
	ov_prefetch_section_1		<=  prefetch_section_1;
	ov_prefetch_section_2		<=  prefetch_section_2;
	o_prefetch_valid_0			<=  prefetch_valid_0;
	o_prefetch_valid_1			<=  prefetch_valid_1;
	o_prefetch_valid_2			<=  prefetch_valid_2;

-- gradient control
	ov_set_gradient_x			<= d2_set_gradient_x;
	ov_set_gradient_y			<= d2_set_gradient_y;
	ov_set_gradient_z			<= d2_set_gradient_z;	
-- gradient control reference
	ov_set_gradient_x_ref 		<= d2_set_gradient_x_ref;
	ov_set_gradient_y_ref 		<= d2_set_gradient_y_ref;
	ov_set_gradient_z_ref 		<= d2_set_gradient_z_ref;
	
	o_gradient_tvalid			<= d1_gradient_tvalid;
					
end Behavioral;
