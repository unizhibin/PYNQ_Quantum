-- ! Use standard library ieee
LIBRARY ieee;
-- ! Use logic elements
USE ieee.std_logic_1164.ALL;
-- ! Use numeric functions
USE IEEE.NUMERIC_STD.ALL;
USE ieee.math_real.ALL;

PACKAGE fpga_tracing_pkg IS

-- Number of bits of data signals
    CONSTANT C_DATA_WIDTH         : integer := 32;
-- width of commands of fpga_tracing
    CONSTANT C_NR_ANALOG_CHAN     : integer := 2;  	-- number of analog input channels
    CONSTANT C_NR_DIGITAL_CHAN    : integer := 32;  -- number of digital input signals
    CONSTANT C_NR_ANALOG_MEMORIES : integer := 2;  	-- number of analog memories
    CONSTANT C_MEM_ADDR_WIDTH     : integer := 26;  -- determines the depth of the memories
    CONSTANT C_NR_TR_BYTES	  	  : integer := integer((real(C_DATA_WIDTH)*real(C_NR_ANALOG_CHAN))/real(8)); 	-- number of bytes DMA transfer the data to the DDR3 or DDR4
-- derived constants
    CONSTANT C_NR_DIGITAL_MEMORIES : integer := integer(ceil(real(C_NR_DIGITAL_CHAN) / real(C_DATA_WIDTH)));
    CONSTANT C_SELECT_MEMORY_WIDTH : integer := integer(ceil(log2(real(C_NR_ANALOG_MEMORIES + C_NR_DIGITAL_MEMORIES))));
    CONSTANT C_SEL_ANALOG_CH_WIDTH : integer := integer(ceil(log2(real(C_NR_ANALOG_CHAN))));
    CONSTANT C_STREAM_DATA_WIDTH   : integer := integer(real(C_NR_TR_BYTES)*real(8));
    CONSTANT C_STREAM_NR_SAMPLE	   : integer :=	integer(ceil(real(C_STREAM_DATA_WIDTH) / real(C_DATA_WIDTH)));
	
    SUBTYPE t_tracing_analog_data IS signed;
-- -- Type deifinition for stream data signal
	-- TYPE t_tracing_stream_data_signals IS ARRAY (natural RANGE <>) OF std_logic_vector(C_DATA_WIDTH - 1 DOWNTO 0);
	
-- Type definition for array of data signals
    TYPE t_tracing_analog_data_signals IS ARRAY (natural RANGE <>) OF t_tracing_analog_data(C_DATA_WIDTH - 1 DOWNTO 0);
-- Type definition for array of data signals
    TYPE t_tracing_data_signals IS ARRAY (natural RANGE <>) OF std_logic_vector(C_DATA_WIDTH - 1 DOWNTO 0);
-- Type definition for stream of data signals
	TYPE t_tracing_stream_signals IS ARRAY (natural RANGE <>) OF std_logic_vector(C_STREAM_DATA_WIDTH - 1 DOWNTO 0);
-- Type definition for array of control signals
    TYPE t_tracing_ctrl_data IS ARRAY (natural RANGE <>) OF unsigned(C_SEL_ANALOG_CH_WIDTH - 1 DOWNTO 0);
END fpga_tracing_pkg;

PACKAGE BODY fpga_tracing_pkg IS
END fpga_tracing_pkg;

