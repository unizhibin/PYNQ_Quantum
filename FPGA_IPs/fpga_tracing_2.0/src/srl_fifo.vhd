----------------------------------------------------------------------------
----                                                                    ----
----                                                                    ----
---- This file is part of the srl_fifo project                          ----
---- http://www.opencores.org/cores/srl_fifo                            ----
----                                                                    ----
---- Description                                                        ----
---- Implementation of srl_fifo IP core according to                    ----
---- srl_fifo IP core specification document.                           ----
----                                                                    ----
---- To Do:                                                             ----
----    NA                                                                ----
----                                                                    ----
---- Author(s):                                                         ----
----   Andrew Mulcock, amulcock@opencores.org                           ----
----                                                                    ----
----------------------------------------------------------------------------
----                                                                    ----
---- Copyright (C) 2008 Authors and OPENCORES.ORG                       ----
----                                                                    ----
---- This source file may be used and distributed without               ----
---- restriction provided that this copyright statement is not          ----
---- removed from the file and that any derivative work contains        ----
---- the original copyright notice and the associated disclaimer.       ----
----                                                                    ----
---- This source file is free software; you can redistribute it         ----
---- and/or modify it under the terms of the GNU Lesser General         ----
---- Public License as published by the Free Software Foundation;       ----
---- either version 2.1 of the License, or (at your option) any         ----
---- later version.                                                     ----
----                                                                    ----
---- This source is distributed in the hope that it will be             ----
---- useful, but WITHOUT ANY WARRANTY; without even the implied         ----
---- warranty of MERCHANTABILITY or FITNESS FOR A PARTICULAR            ----
---- PURPOSE. See the GNU Lesser General Public License for more        ----
---- details.                                                           ----
----                                                                    ----
---- You should have received a copy of the GNU Lesser General          ----
---- Public License along with this source; if not, download it         ----
---- from http://www.opencores.org/lgpl.shtml                           ----
----                                                                    ----
----------------------------------------------------------------------------
----                                                                    ----
-- CVS Revision History                                                 ----
----                                                                    ----
-- $Log: not supported by cvs2svn $                                                                ----
----                                                                    ----
----                                                                    ----
-- quick description
--
--  Based upon the using a shift register as a fifo which has been
--   around for years ( decades ), but really came of use to VHDL
--   when the Xilinx FPGA's started having SRL's.
--
--  In my view, the definitive article on shift register logic fifo's
--   comes from Mr Chapman at Xilinx, in the form of his BBFIFO
--    tecXeclusive article, which as at early 2008, Xilinx have
--     removed.
--
--
-- using Xilinx ISE 10.1 and later, the tools are getting real clever.
--   In previous version of ISE, SRL inferance was not this clever.
--     now if one infers a 32 bit srl in a device that has inherantly 16
--      bit srls, then an srl and a series of registers was created.
--   In 10,1 and later, if you infer a 32 bit srl for a device with
--    16 bit srls in, then you end up with the cascaded srls as expected.
--
--    Well done Xilinx..
--

LIBRARY IEEE;
USE IEEE.STD_LOGIC_1164.ALL;
USE ieee.NUMERIC_STD.ALL;
USE ieee.math_real.ALL;


ENTITY srl_fifo IS
    GENERIC (
        G_DATA_WIDTH : integer := 8;    -- set to how wide fifo is to be
        G_SRL_LENGTH : integer := 16  -- set to srl 'type' 16 or 32 bit length
        );
    PORT (
        clk            : IN  std_logic;
        reset          : IN  std_logic;
        iv_data_in     : IN  std_logic_vector (G_DATA_WIDTH -1 DOWNTO 0);
        ov_data_out    : OUT std_logic_vector (G_DATA_WIDTH -1 DOWNTO 0);
        i_write        : IN  std_logic;
        i_read         : IN  std_logic;
        o_full         : OUT std_logic;
        o_half_full    : OUT std_logic;
        o_data_present : OUT std_logic
        );

-- Declarations

END srl_fifo;
--
------------------------------------------------------------------------------------
--

ARCHITECTURE rtl OF srl_fifo IS
--
------------------------------------------------------------------------------------
--

------------------------------------------------------------------------------------
--
------------------------------------------------------------------------------------
--

    CONSTANT pointer_vec : integer := integer(ceil(log2(real(G_SRL_LENGTH))));  -- set to number of bits needed to store pointer = log2(G_SRL_LENGTH)

    TYPE srl_array IS ARRAY (G_SRL_LENGTH - 1 DOWNTO 0) OF std_logic_vector (G_DATA_WIDTH - 1 DOWNTO 0);
    SIGNAL fifo_store : srl_array := (OTHERS => (OTHERS => '0'));

    SIGNAL pointer : integer RANGE 0 TO G_SRL_LENGTH - 1;

    SIGNAL pointer_zero  : std_logic;
    SIGNAL pointer_full  : std_logic;
    SIGNAL valid_write   : std_logic;
    SIGNAL half_full_int : std_logic_vector(pointer_vec - 1 DOWNTO 0);

    SIGNAL empty       : std_logic := '1';
    SIGNAL valid_count : std_logic;

------------------------------------------------------------------------------------
--
------------------------------------------------------------------------------------
--
BEGIN

    -- Valid write, high when valid to write data to the store.
    valid_write <= '1' WHEN
                   (
                       (i_read = '1' AND i_write = '1')
                       OR
                       (i_write = '1' AND pointer_full = '0')
                       ) ELSE '0';

    -- data store SRL's
    data_srl : PROCESS (clk)
    BEGIN
        IF rising_edge(clk) THEN
            IF valid_write = '1' THEN
                fifo_store <= fifo_store(fifo_store'left - 1 DOWNTO 0) & iv_data_in;
            END IF;
        END IF;
    END PROCESS;


    ov_data_out <= fifo_store(pointer);

    PROCESS (clk)
    BEGIN
        IF rising_edge(clk) THEN
            IF reset = '1' THEN
                empty <= '1';
            ELSIF empty = '1' AND i_write = '1' THEN
                empty <= '0';
            ELSIF pointer_zero = '1' AND i_read = '1' AND i_write = '0' THEN
                empty <= '1';
            END IF;
        END IF;
    END PROCESS;


--      W       R       Action
--      0       0       pointer <= pointer
--      0       1       pointer <= pointer - 1  Read, but no write, so less data in counter
--      1       0       pointer <= pointer + 1  Write, but no read, so more data in fifo
--      1       1       pointer <= pointer              Read and write, so same number of words in fifo
--

    valid_count <= '1' WHEN
                   (
                       (i_write = '1' AND i_read = '0' AND pointer_full = '0' AND empty = '0')
                       OR
                       (i_write = '0' AND i_read = '1' AND pointer_zero = '0')
                       ) ELSE '0';
    PROCESS (clk)
    BEGIN
        IF rising_edge(clk) THEN
            IF valid_count = '1' THEN
                IF i_write = '1' THEN
                    pointer <= pointer + 1;
                ELSE
                    pointer <= pointer - 1;
                END IF;
            END IF;
        END IF;
    END PROCESS;


    -- Detect when pointer is zero and maximum
    pointer_zero <= '1' WHEN pointer = 0                ELSE '0';
    pointer_full <= '1' WHEN pointer = G_SRL_LENGTH - 1 ELSE '0';

    -- assign internal signals to outputs
    o_full         <= pointer_full;
    half_full_int  <= std_logic_vector(to_unsigned(pointer, pointer_vec));
    o_half_full    <= half_full_int(half_full_int'left);
    o_data_present <= NOT(empty);

END rtl;

------------------------------------------------------------------------------------
--
------------------------------------------------------------------------------------

