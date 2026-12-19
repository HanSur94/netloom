EESchema Schematic File Version 4
LIBS:demo-cache
EELAYER 29 0
EELAYER END
$Descr A4 11693 8268
encoding utf-8
Sheet 1 1
Title "demo"
Date ""
Rev ""
Comp ""
Comment1 ""
Comment2 ""
Comment3 ""
Comment4 ""
$EndDescr
$Comp
L demo-cache:R R1
U 1 1 5A000001
P 3000 3000
F 0 "R1" H 3070 3046 50  0000 L CNN
F 1 "10k" H 3070 2954 50  0000 L CNN
F 2 "demo:R_0805" V 2930 3000 50  0001 C CNN
F 3 "" H 3000 3000 50  0001 C CNN
	1    3000 3000
	1    0    0    -1
$EndComp
$Comp
L demo-rescue:C-RESCUE-demo C1
U 1 1 5A000002
P 4000 3000
F 0 "C1" H 4115 3046 50  0000 L CNN
F 1 "100n" H 4115 2954 50  0000 L CNN
F 2 "demo:C_0805" H 4038 2850 50  0001 C CNN
F 3 "" H 4000 3000 50  0001 C CNN
	1    4000 3000
	1    0    0    -1
$EndComp
Wire Wire Line
	3000 3150 4000 3150
$EndSCHEMATC
