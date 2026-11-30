----------------------------------------------------------------------------------
-- Company: IIS universtity of stuttgart
-- Engineer: Zhibin Zhao 
-- 
-- Create Date: 27.07.2022 16:42:39
-- Design Name: 
-- Module Name: fpga_master_stream_cu - Behavioral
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
-- Version 0.02 Zhibin 32 bit stream form fixed bug 18.02.2023
----------------------------------------------------------------------------------
library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;
use work.fpga_tracing_pkg.ALL;
USE ieee.math_real.ALL;

entity fpga_master_stream_cu is

  generic 
  (
	C_S_AXI_DATA_WIDTH	: integer	:= 32
  );
  
  port 
  ( 
	clk 				: in std_logic;
	rstn 				: in std_logic;
	-- start tracing and stream transfer	
	i_start_stream 		: in std_logic;
	-- data stream 	
	iv_analog_stream 	: in std_logic_vector(C_STREAM_DATA_WIDTH - 1 DOWNTO 0);
	-- rising_edge  available data 	
	i_sample_clk 		: in std_logic; 
	-- input busy signal from tracing block
	i_busy 				: in std_logic;
	-- number of packge, total samples = number of rx package * nr_sample 	
	iv_nr_rx_pulse 		: in std_logic_vector(C_S_AXI_DATA_WIDTH - 1 DOWNTO 0);
	-- axi4 stream already to recive the data 		
	i_master_ready 		: in std_logic;
	-- all the analog data in stream form	
	ov_analog_stream 	: out std_logic_vector(C_STREAM_DATA_WIDTH - 1 DOWNTO 0);
    -- axi stream control valid to send the sample 	
	o_valid 			: out std_logic;
	-- axi the last data of the sample 	
	o_tlast 			: out std_logic;
 	-- control arm system 	
	o_auto_trigger 		: out std_logic;
 	-- input trigger signal	
	i_trigger			: in std_logic;
	-- type arm 0, single shot 1	
	i_type_stream		: in std_logic;
	-- number samples of 1 set package	
	iv_nr_sample		: in std_logic_vector(C_S_AXI_DATA_WIDTH - 1 downto 0);	
	-- rest total samples 
	ov_rest_samples		: out std_logic_vector(C_S_AXI_DATA_WIDTH - 1 downto 0);
	-- stream master busy signal
	o_stream_busy		: out std_logic
  );
end fpga_master_stream_cu;

architecture Behavioral of fpga_master_stream_cu is

	signal nr_sample : integer := 0;	
	type t_state is ( 
						IDLE,        -- This is the initial/idle state
						TRIGGER_ARM,
						TRIGGER_SINGLESHOT,
						SEND_STREAM, -- In this state the stream data is output through M_AXIS_TDATA
						WAIT_FINISH
					);      
	-- State variable                                                                 
	signal state : t_state := IDLE;	
	signal nr_rx_pulse     : integer := 0;	
	signal cnt_sample      : integer := 0;
	signal cnt_pkg         : integer := 0;
	signal cnt_total_samples : integer := 0;
	signal valid_i,
			tlast,
			d1_tlast: std_logic := '0';
	
begin
	-- inst_srl_fifo: ENTITY work.srl_fifo(rtl)
		-- GENERIC MAP 
		-- (
			-- G_DATA_WIDTH		=> C_STREAM_DATA_WIDTH,
			-- G_SRL_LENGTH		=> 8
		-- )		
		-- PORT MAP
		-- (
			-- clk => clk,
			-- reset => not(rstn),
			-- iv_data_in => iv_analog_stream,
			-- ov_data_out => ov_analog_stream,
			-- i_write => i_sample_clk,
			-- i_read => i_master_ready, 
			-- o_full => open, 
			-- o_half_full => open,
			-- o_data_present => open
		-- );

	-- Control state machine implementation                                               
	process(clk)                                                                        
		begin                                                                                       
			if (rising_edge (clk)) then
				o_auto_trigger <= '0';
				d1_tlast	<= tlast;
				if(rstn = '0') then -- Synchronous reset (active low)                                                     
					state      	  <= IDLE;
					nr_rx_pulse	  <= 0;
					cnt_pkg		  <= 0;
					cnt_sample 	  <= 0;
					cnt_total_samples <= 0;
					d1_tlast	  <= '0';
				else 		
					case (state) is                                                             
						when IDLE => 
							cnt_pkg <= 0;
							if i_start_stream = '1' and i_master_ready = '1' then     -- stream bus must be ready
								nr_sample 		<= to_integer(unsigned(iv_nr_sample));							
								nr_rx_pulse 	<= to_integer(unsigned(iv_nr_rx_pulse));
								cnt_total_samples <= to_integer(unsigned(iv_nr_sample)) * to_integer(unsigned(iv_nr_rx_pulse));
								if i_type_stream = '1' then
									state 			<= TRIGGER_SINGLESHOT;
								else
									state 			<= TRIGGER_ARM;
									o_auto_trigger 	<= '1';
								end if;
							else
								state 			<= IDLE;
							end if;	
						when TRIGGER_SINGLESHOT =>
							o_auto_trigger 	<= '1';
							state	<= SEND_STREAM;
						when TRIGGER_ARM =>
							if i_trigger = '1' then 
								state 	<= SEND_STREAM;
							else
								state 	<= TRIGGER_ARM;
							end if;
						when SEND_STREAM  =>
							valid_i <= i_sample_clk;
							if i_master_ready = '1' then					-- if stream master still busy will wait the ready signal to 1
								if (cnt_sample = nr_sample)and(i_sample_clk = '1')then 
									valid_i <= '0';
									state <= WAIT_FINISH;
									cnt_sample <= 0;
								else
									state <= SEND_STREAM;
									if i_sample_clk = '1' then 
										cnt_sample <= cnt_sample + 1;										-- step2 should be changed
										state <= SEND_STREAM;
										cnt_total_samples <= cnt_total_samples - 1;
									else
										cnt_total_samples <= cnt_total_samples;									
										cnt_sample <= cnt_sample;										-- step2 should be changed
									end if;									
								end if;
							else
								state 		<= SEND_STREAM;
								cnt_sample 	<= cnt_sample;	
							end if;
							
						when WAIT_FINISH =>
							if i_busy = '0' and i_master_ready = '1' then  -- if tracing finished and master ready go to the next step
								if cnt_pkg = (nr_rx_pulse - 1) then		   -- if package transfer is finished go to idle else counter + 1 
									state <= IDLE;
								else
									if i_type_stream = '1' then
										state 			<= TRIGGER_SINGLESHOT;
									else
										state 			<= TRIGGER_ARM;
										o_auto_trigger 	<= '1';
									end if;
									cnt_pkg <= cnt_pkg + 1;
								end if;
							else
								state <= WAIT_FINISH;
							end if;
							
						when others    =>                                                                   
							state <= IDLE;   
							                                                        															
					end case;
				end if;	
			end if;                                                                                   
	end process;
	
	
	-- counter for total number of samples
	
	process(clk)
	begin
		if rising_edge (clk) then
		  if rstn = '0' then 
			o_stream_busy <= '0';
			ov_rest_samples <= (others => '0');
		  else 
				if cnt_total_samples > 0 then 
					o_stream_busy <= '1';
				else
					o_stream_busy <= '0';
				end if;
				ov_rest_samples <= std_logic_vector(to_unsigned(cnt_total_samples,ov_rest_samples'length));		
		  end if;	
		end if;
	end process;
	
	tlast <= '1' when (cnt_pkg =(nr_rx_pulse - 1) and (cnt_sample = nr_sample - 1)and(i_sample_clk = '1')) else '0';
	o_tlast <= d1_tlast;
	o_valid <= valid_i;
	ov_analog_stream <= iv_analog_stream;
	
end Behavioral;
