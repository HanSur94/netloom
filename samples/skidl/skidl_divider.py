from skidl import Part, Net, ERC, generate_netlist, set_default_tool, KICAD10, POWER

set_default_tool(KICAD10)

R1 = Part("Device", "R", value="1k")
R2 = Part("Device", "R", value="1k")

in_ = Net("in")
out = Net("out")
gnd = Net("0")
in_.drive = POWER

in_ += R1[1]
R1[2] += out
out += R2[1]
R2[2] += gnd

ERC()
generate_netlist(file_="skidl_divider.net")
print("NETLIST_OK")
