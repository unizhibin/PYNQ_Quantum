# Definitional proc to organize widgets for parameters.
proc init_gui { IPINST } {
  ipgui::add_param $IPINST -name "Component_Name"
  #Adding Page
  set Page_0 [ipgui::add_page $IPINST -name "Page 0"]
  ipgui::add_param $IPINST -name "C_GRADIENT_DAC_WIDTH" -parent ${Page_0}
  set addr_width [ipgui::add_param $IPINST -name "C_S00_AXI_ADDR_WIDTH" -parent ${Page_0}]
  set data_width [ipgui::add_param $IPINST -name "C_S00_AXI_DATA_WIDTH" -parent ${Page_0}]
  set_property enabled false ${addr_width}
  set_property enabled false ${data_width}
  set_property tooltip {v4.1 has a fixed 32-word (128-byte) register map.} ${addr_width}
  set_property tooltip {v4.1 uses 32-bit AXI4-Lite data words.} ${data_width}

  set Interface_Metadata [ipgui::add_group $IPINST -name "Downstream AXI-Stream Metadata" -parent ${Page_0}]
  set ch0_freq [ipgui::add_param $IPINST -name "C_M_AXIS_CONFIG_CH0_FREQ_HZ" -parent ${Interface_Metadata}]
  set ch1_freq [ipgui::add_param $IPINST -name "C_M_AXIS_CONFIG_CH1_FREQ_HZ" -parent ${Interface_Metadata}]
  set gradient_freq [ipgui::add_param $IPINST -name "C_M_AXIS_GRADIENT_FREQ_HZ" -parent ${Interface_Metadata}]
  set_property tooltip {Declared downstream frequency for M_AXIS_CONFIG_CH0. Metadata only; PulseGen RTL remains clocked by s00_axi_aclk.} ${ch0_freq}
  set_property tooltip {Declared downstream frequency for M_AXIS_CONFIG_CH1. Metadata only; PulseGen RTL remains clocked by s00_axi_aclk.} ${ch1_freq}
  set_property tooltip {Declared downstream frequency for M_AXIS_GRADIENT. Metadata only; PulseGen RTL remains clocked by s00_axi_aclk.} ${gradient_freq}


}

proc update_PARAM_VALUE.C_GRADIENT_DAC_WIDTH { PARAM_VALUE.C_GRADIENT_DAC_WIDTH } {
	# Procedure called to update C_GRADIENT_DAC_WIDTH when any of the dependent parameters in the arguments change
}

proc validate_PARAM_VALUE.C_GRADIENT_DAC_WIDTH { PARAM_VALUE.C_GRADIENT_DAC_WIDTH } {
	# Procedure called to validate C_GRADIENT_DAC_WIDTH
	return true
}

proc update_PARAM_VALUE.C_S00_AXI_ADDR_WIDTH { PARAM_VALUE.C_S00_AXI_ADDR_WIDTH } {
	# Procedure called to update C_S00_AXI_ADDR_WIDTH when any of the dependent parameters in the arguments change
}

proc validate_PARAM_VALUE.C_S00_AXI_ADDR_WIDTH { PARAM_VALUE.C_S00_AXI_ADDR_WIDTH } {
	if {[get_property value ${PARAM_VALUE.C_S00_AXI_ADDR_WIDTH}] != 7} {
		set_property errmsg {C_S00_AXI_ADDR_WIDTH must be 7 for the v4.1 128-byte map.} ${PARAM_VALUE.C_S00_AXI_ADDR_WIDTH}
		return false
	}
	return true
}

proc update_PARAM_VALUE.C_S00_AXI_DATA_WIDTH { PARAM_VALUE.C_S00_AXI_DATA_WIDTH } {
	# Procedure called to update C_S00_AXI_DATA_WIDTH when any of the dependent parameters in the arguments change
}

proc validate_PARAM_VALUE.C_S00_AXI_DATA_WIDTH { PARAM_VALUE.C_S00_AXI_DATA_WIDTH } {
	if {[get_property value ${PARAM_VALUE.C_S00_AXI_DATA_WIDTH}] != 32} {
		set_property errmsg {C_S00_AXI_DATA_WIDTH must be 32 in v4.1.} ${PARAM_VALUE.C_S00_AXI_DATA_WIDTH}
		return false
	}
	return true
}

proc update_PARAM_VALUE.C_M_AXIS_CONFIG_CH0_FREQ_HZ { PARAM_VALUE.C_M_AXIS_CONFIG_CH0_FREQ_HZ } {
}

proc validate_PARAM_VALUE.C_M_AXIS_CONFIG_CH0_FREQ_HZ { PARAM_VALUE.C_M_AXIS_CONFIG_CH0_FREQ_HZ } {
	if {[get_property value ${PARAM_VALUE.C_M_AXIS_CONFIG_CH0_FREQ_HZ}] <= 0} {
		set_property errmsg {The declared M_AXIS_CONFIG_CH0 frequency must be greater than zero.} ${PARAM_VALUE.C_M_AXIS_CONFIG_CH0_FREQ_HZ}
		return false
	}
	return true
}

proc update_PARAM_VALUE.C_M_AXIS_CONFIG_CH1_FREQ_HZ { PARAM_VALUE.C_M_AXIS_CONFIG_CH1_FREQ_HZ } {
}

proc validate_PARAM_VALUE.C_M_AXIS_CONFIG_CH1_FREQ_HZ { PARAM_VALUE.C_M_AXIS_CONFIG_CH1_FREQ_HZ } {
	if {[get_property value ${PARAM_VALUE.C_M_AXIS_CONFIG_CH1_FREQ_HZ}] <= 0} {
		set_property errmsg {The declared M_AXIS_CONFIG_CH1 frequency must be greater than zero.} ${PARAM_VALUE.C_M_AXIS_CONFIG_CH1_FREQ_HZ}
		return false
	}
	return true
}

proc update_PARAM_VALUE.C_M_AXIS_GRADIENT_FREQ_HZ { PARAM_VALUE.C_M_AXIS_GRADIENT_FREQ_HZ } {
}

proc validate_PARAM_VALUE.C_M_AXIS_GRADIENT_FREQ_HZ { PARAM_VALUE.C_M_AXIS_GRADIENT_FREQ_HZ } {
	if {[get_property value ${PARAM_VALUE.C_M_AXIS_GRADIENT_FREQ_HZ}] <= 0} {
		set_property errmsg {The declared M_AXIS_GRADIENT frequency must be greater than zero.} ${PARAM_VALUE.C_M_AXIS_GRADIENT_FREQ_HZ}
		return false
	}
	return true
}


proc update_MODELPARAM_VALUE.C_GRADIENT_DAC_WIDTH { MODELPARAM_VALUE.C_GRADIENT_DAC_WIDTH PARAM_VALUE.C_GRADIENT_DAC_WIDTH } {
	# Procedure called to set VHDL generic/Verilog parameter value(s) based on TCL parameter value
	set_property value [get_property value ${PARAM_VALUE.C_GRADIENT_DAC_WIDTH}] ${MODELPARAM_VALUE.C_GRADIENT_DAC_WIDTH}
}

proc update_MODELPARAM_VALUE.C_S00_AXI_DATA_WIDTH { MODELPARAM_VALUE.C_S00_AXI_DATA_WIDTH PARAM_VALUE.C_S00_AXI_DATA_WIDTH } {
	# Procedure called to set VHDL generic/Verilog parameter value(s) based on TCL parameter value
	set_property value [get_property value ${PARAM_VALUE.C_S00_AXI_DATA_WIDTH}] ${MODELPARAM_VALUE.C_S00_AXI_DATA_WIDTH}
}

proc update_MODELPARAM_VALUE.C_S00_AXI_ADDR_WIDTH { MODELPARAM_VALUE.C_S00_AXI_ADDR_WIDTH PARAM_VALUE.C_S00_AXI_ADDR_WIDTH } {
	# Procedure called to set VHDL generic/Verilog parameter value(s) based on TCL parameter value
	set_property value [get_property value ${PARAM_VALUE.C_S00_AXI_ADDR_WIDTH}] ${MODELPARAM_VALUE.C_S00_AXI_ADDR_WIDTH}
}

proc update_MODELPARAM_VALUE.C_M_AXIS_CONFIG_CH0_FREQ_HZ { MODELPARAM_VALUE.C_M_AXIS_CONFIG_CH0_FREQ_HZ PARAM_VALUE.C_M_AXIS_CONFIG_CH0_FREQ_HZ } {
	set_property value [get_property value ${PARAM_VALUE.C_M_AXIS_CONFIG_CH0_FREQ_HZ}] ${MODELPARAM_VALUE.C_M_AXIS_CONFIG_CH0_FREQ_HZ}
}

proc update_MODELPARAM_VALUE.C_M_AXIS_CONFIG_CH1_FREQ_HZ { MODELPARAM_VALUE.C_M_AXIS_CONFIG_CH1_FREQ_HZ PARAM_VALUE.C_M_AXIS_CONFIG_CH1_FREQ_HZ } {
	set_property value [get_property value ${PARAM_VALUE.C_M_AXIS_CONFIG_CH1_FREQ_HZ}] ${MODELPARAM_VALUE.C_M_AXIS_CONFIG_CH1_FREQ_HZ}
}

proc update_MODELPARAM_VALUE.C_M_AXIS_GRADIENT_FREQ_HZ { MODELPARAM_VALUE.C_M_AXIS_GRADIENT_FREQ_HZ PARAM_VALUE.C_M_AXIS_GRADIENT_FREQ_HZ } {
	set_property value [get_property value ${PARAM_VALUE.C_M_AXIS_GRADIENT_FREQ_HZ}] ${MODELPARAM_VALUE.C_M_AXIS_GRADIENT_FREQ_HZ}
}

