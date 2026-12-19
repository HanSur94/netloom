// Parts the simulation palette offers: KiCad's Simulation_SPICE models plus
// the Device passives (ngspice reads R/C/L straight from the value).

export interface PaletteItem {
  label: string;
  libId: string;
  value?: string;
  key?: string; // shortcut in the sim workspace
  hint: string;
}

export const PALETTE_GROUPS: { title: string; items: PaletteItem[] }[] = [
  {
    title: "Passive",
    items: [
      { label: "Resistor", libId: "Device:R", value: "1k", hint: "value: 1k, 4.7k, 1Meg" },
      { label: "Capacitor", libId: "Device:C", value: "100n", hint: "value: 100n, 10u" },
      { label: "Inductor", libId: "Device:L", value: "10u", hint: "value: 10u, 1m" },
    ],
  },
  {
    title: "Sources",
    items: [
      { label: "DC voltage", libId: "Simulation_SPICE:VDC", hint: "value = volts" },
      { label: "Sine", libId: "Simulation_SPICE:VSIN", hint: "offset, amplitude, frequency; AC 1 for AC analysis" },
      { label: "Pulse", libId: "Simulation_SPICE:VPULSE", hint: "square / clock / step" },
      { label: "DC current", libId: "Simulation_SPICE:IDC", hint: "value = amps" },
      { label: "Sine current", libId: "Simulation_SPICE:ISIN", hint: "offset, amplitude, frequency" },
    ],
  },
  {
    title: "Semiconductors",
    items: [
      { label: "Diode", libId: "Simulation_SPICE:D", hint: "generic diode model" },
      { label: "NPN", libId: "Simulation_SPICE:NPN", hint: "Gummel-Poon, default parameters" },
      { label: "PNP", libId: "Simulation_SPICE:PNP", hint: "Gummel-Poon, default parameters" },
      { label: "NMOS", libId: "Simulation_SPICE:NMOS", hint: "VDMOS, default parameters" },
      { label: "PMOS", libId: "Simulation_SPICE:PMOS", hint: "VDMOS, default parameters" },
      { label: "Op-amp", libId: "Simulation_SPICE:OPAMP", hint: "ideal-ish macro model, needs supplies" },
    ],
  },
  {
    title: "Reference",
    items: [{ label: "Ground", libId: "power:GND", key: "g", hint: "node 0 — every circuit needs one" }],
  },
];

export const PALETTE: PaletteItem[] = PALETTE_GROUPS.flatMap((g) => g.items);
