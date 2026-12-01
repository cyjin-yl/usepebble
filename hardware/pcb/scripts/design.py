"""Electrical source table and placement for Pebble rev A0 (millimetres)."""
from dataclasses import dataclass, field
from uuid import uuid5, NAMESPACE_URL

def uid(name):
    return str(uuid5(NAMESPACE_URL,'Pebble/A0/'+name))

@dataclass
class Symbol:
    footprint: str
    left: list
    right: list = field(default_factory=list)
    style: str = 'ic'

@dataclass
class Part:
    sheet: int
    symbol: str
    ref: str
    value: str
    nets: dict
    sch: tuple
    pcb: tuple
    mpn: str = ''
    dnp: bool = False

S = {}
P = []

def sym(key, fp, left, right=(), style='ic'):
    def expand(rows):
        return [(str(x[0]), x[1], x[2] if len(x) == 3 else 'passive') for x in rows]
    S[key] = Symbol(fp, expand(left), expand(right), style)

def part(sheet, key, ref, value, nets, sch, pcb=(), mpn='', dnp=False):
    P.append(Part(sheet,key,ref,value,{str(k):v for k,v in nets.items()},sch,pcb,mpn,dnp))

def passives(sheet, ref, key, value, a, b, sch, pcb, mpn='', dnp=False):
    part(sheet,key,ref,value,{1:a,2:b},sch,pcb,mpn,dnp)
sym('R','PebbleVendor:Resistor_SMD__R_0402_1005Metric',[(1,'~')],[(2,'~')], 'r')
sym('C','PebbleVendor:Capacitor_SMD__C_0402_1005Metric',[(1,'~')],[(2,'~')], 'c')
sym('C0805','PebbleVendor:Capacitor_SMD__C_0805_2012Metric',[(1,'~')],[(2,'~')], 'c')
sym('Fuse','PebbleVendor:Fuse__Fuse_0805_2012Metric',[(1,'~')],[(2,'~')], 'r')
sym('Schottky','PebbleVendor:Diode_SMD__D_SOD-123F',[(2,'A')],[(1,'K')], 'd')
sym('Crystal','PebbleVendor:Crystal__Crystal_SMD_3225-4Pin_3.2x2.5mm',[(1,'XI'),(2,'Case')],[(3,'XO'),(4,'Case')], 'xtal')
sym('UFL','PebbleVendor:Connector_Coaxial__U.FL_Hirose_U.FL-R-SMT-1_Vertical',[(1,'RF'),(2,'SHIELD')])
sym('TP','PebbleVendor:TestPoint__TestPoint_Pad_D1.5mm',[(1,'~')],style='tp')
sym('Mount','PebbleVendor:MountingHole__MountingHole_2.7mm_M2.5',[],style='mh')
sym('Flag','',[(1,'~','power_out')],style='flag')
sym('AP2112K','PebbleVendor:Package_TO_SOT_SMD__SOT-23-5',[(1,'VIN','power_in'),(3,'EN','input'),(2,'GND','power_in')],[(5,'VOUT','power_out'),(4,'NC','no_connect')])
sym('USB_C','PebbleVendor:Connector_USB__USB_C_Receptacle_GCT_USB4105-xx-A_16P_TopMnt_Horizontal',
    [(i,k) for i,k in [('A1','GND'),('A12','GND'),('B1','GND'),('B12','GND'),('S1','SHIELD'),('A8','SBU1'),('B8','SBU2')]],
    [(i,k) for i,k in [('A4','VBUS'),('A9','VBUS'),('B4','VBUS'),('B9','VBUS'),('A5','CC1'),('B5','CC2'),('A6','D+'),('B6','D+'),('A7','D-'),('B7','D-')]])
CH582 = ['PA11/X32KO','PA10/X32KI','VDCID','VSW','VDD33/VIO33','PA8/RXD1','PA9/TXD1','PB15/TCK','PB14/TIO','PB13/USB2+','PB12/USB2-','PB11/USB+','PB10/USB-','PB7/TXD0','PB4/RXD0','PB23/RST#','PB22/BOOT#','X32MO','X32MI','VINTA','ANT','VDCIA','PA4/RXD3','PA5/TXD3','PA15','PA14','PA13','PA12','EP GND']

def mcu_pin(i):
    t=('power_in' if i in (5,29) else 'passive' if i in (3,4,20,21,22) else 'input' if i in (6,16,19) else 'output' if i in (7,18) else 'bidirectional')
    return (i,CH582[i-1],t)

m_left=[5,3,4,22,20,29,19,18,1,2,6,7,14,15]
sym('CH582F','PebbleVendor:Package_DFN_QFN__WQFN-28-1EP_4x4mm_P0.4mm_EP2.7x2.7mm',[mcu_pin(i) for i in m_left],[mcu_pin(i) for i in range(1,30) if i not in m_left])

# Sources, external interface constraints and assembly bring-up: ../ELECTRICAL.md.
G, V = 'GND', '3V3'
VBUS, VD, OR, BAT, SYS = 'USB_VBUS', 'DOCK_5V', 'CHARGER_IN', 'VBAT', 'VSYS'
S3_GND = {1,2,42,43,*range(46,66)}
S3_IO = {**{i+4:f'GPIO{i}' for i in range(22)},26:'GPIO26',27:'GPIO47',28:'GPIO33',29:'GPIO34',30:'GPIO48',31:'GPIO35',32:'GPIO36',33:'GPIO37',34:'GPIO38',35:'GPIO39',36:'GPIO40',37:'GPIO41',38:'GPIO42',39:'GPIO43/U0TXD',40:'GPIO44/U0RXD',41:'GPIO45',44:'GPIO46'}
sym('ESP32_S3_MINI_1','Pebble:ESP32-S3-MINI-1',
    [(3,'3V3','power_in'),(45,'CHIP_PU','input')]+[(n,name,'bidirectional') for n,name in S3_IO.items()],
    [(n,'GND','power_in') for n in sorted(S3_GND)])
sym('BQ24074','PebbleVendor:Package_DFN_QFN__VQFN-16-1EP_3x3mm_P0.5mm_EP1.68x1.68mm',
    [(13,'IN','power_in'),(4,'CE#','input'),(6,'EN1','input'),(5,'EN2','input'),(1,'TS'),(12,'ILIM'),(14,'TMR'),(8,'VSS','power_in'),(17,'EP','power_in')],
    [(10,'OUT','power_out'),(11,'OUT'),(2,'BAT'),(3,'BAT'),(16,'ISET'),(15,'ITERM'),(7,'PGOOD#','open_collector'),(9,'CHG#','open_collector')])
sym('TPS63070','Pebble:TI_RNM0015A',
    [(12,'VIN','power_in'),(13,'VIN','power_in'),(14,'EN','input'),(1,'PS/SYNC','input'),(15,'VSEL','input'),(3,'VAUX'),(4,'GND','power_in'),(10,'PGND','power_in')],
    [(11,'L1'),(9,'L2'),(7,'VOUT','power_out'),(8,'VOUT'),(5,'FB','input'),(6,'FB2'),(2,'PG','open_collector')])
sym('L','PebbleVendor:Inductor_SMD__L_Coilcraft_XxL4020',[(1,'~')],[(2,'~')],'r')
sym('C0603','PebbleVendor:Capacitor_SMD__C_0603_1608Metric',[(1,'~')],[(2,'~')],'c')
sym('TPD2E2U06','PebbleVendor:Package_TO_SOT_SMD__SOT-323_SC-70',[(1,'IO1'),(2,'IO2'),(3,'GND')])
sym('TPS22918','PebbleVendor:Package_TO_SOT_SMD__SOT-23-6',[(1,'VIN','power_in'),(3,'ON','input'),(2,'GND','power_in')],[(6,'VOUT','power_out'),(5,'QOD'),(4,'CT')])
sym('LVC1G125','PebbleVendor:Package_TO_SOT_SMD__SOT-23-5',[(2,'A','input'),(1,'OE#','input'),(3,'GND','power_in')],[(5,'VCC','power_in'),(4,'Y','tri_state')])
sym('QN','PebbleVendor:Package_TO_SOT_SMD__SOT-23',[(1,'G')],[(3,'D'),(2,'S')])
sym('Pair','PebbleVendor:Button_Switch_SMD__SW_SPST_PTS645Sx43SMTR92',[(1,'~')],[(2,'~')],'sw')
sym('BAT_CONN','PebbleVendor:Connector_JST__JST_PH_B3B-PH-K_1x03_P2.00mm_Vertical',[(1,'BAT+'),(2,'10k NTC'),(3,'GND')])
sym('OLED','PebbleVendor:Connector_PinHeader_2.54mm__PinHeader_1x04_P2.54mm_Vertical',[(1,'GND'),(2,'3V3'),(3,'SCL'),(4,'SDA')])
sym('Dock','Pebble:Pogo_1x05_P2.54_D1.65',[(i,n) for i,n in enumerate(['GND','5V INPUT','SDA','SCL','GPIO'],1)])
sym('ISP','Pebble:ISP_2x04_P1.27_D0.85',[(i,n) for i,n in enumerate(['GND','3V3 REF','RESET#','BOOT#','TCK','TIO','ISP D+','ISP D-'],1)])

# Coordinates are schematic only; layout owns PCB placement.
def r(ref,value,a,b,x,y,mpn='',dnp=False): passives(0,ref,'R',value,a,b,(x,y),(),mpn,dnp)
def c(ref,key,value,a,x,y,mpn=''): passives(0,ref,key,value,a,G,(x,y),(),mpn)
part(0,'ESP32_S3_MINI_1','U1','ESP32-S3-MINI-1-N8',{
    **{i:G for i in S3_GND},3:V,4:'ESP_BOOT_N',5:'VBAT_ADC',6:'PAIR_N',
    **{8+j:f'CH{j+1}_EN' for j in range(4)},**{12+j:f'CH{j+1}_TX' for j in range(4)},
    16:'I2C_SDA',17:'I2C_SCL',18:'DOCK_GPIO',19:'CHG_500_EN',20:'USB_PRESENT_N',21:'CHG_MODE_EN2',
    23:'USB_DM',24:'USB_DP',45:'ESP_EN',39:'ESP_UART0_TX',40:'ESP_UART0_RX',
},(75,106),mpn='Espressif ESP32-S3-MINI-1-N8')
part(0,'USB_C','J1','USB4105-GF-A',{**{i:G for i in ['A1','A12','B1','B12','S1']},**{i:VBUS for i in ['A4','A9','B4','B9']},'A5':'USB_CC1','B5':'USB_CC2','A6':'CONN_DP','B6':'CONN_DP','A7':'CONN_DM','B7':'CONN_DM'},(187,67),mpn='GCT USB4105-GF-A')
part(0,'TPD2E2U06','U2','TPD2E2U06',{1:'CONN_DP',2:'CONN_DM',3:G},(257,72),mpn='TI TPD2E2U06DCKR')
r('R1','5.1k 1%','USB_CC1',G,185,98)
r('R2','5.1k 1%','USB_CC2',G,232,98)
r('R3','22R','CONN_DM','USB_DM',185,113)
r('R4','22R','CONN_DP','USB_DP',232,113)
part(0,'QN','Q1','2N7002',{1:'VBUS_GATE',2:G,3:'USB_PRESENT_N'},(338,57),mpn='Nexperia 2N7002,215')
r('R5','10k',V,'USB_PRESENT_N',353,76)
r('R6','100k',VBUS,'VBUS_GATE',341,92)
r('R7','1M','VBUS_GATE',G,357,107)

part(0,'BAT_CONN','J2','PROTECTED LiPo + NTC',{1:BAT,2:'BAT_NTC',3:G},(345,141),mpn='JST B3B-PH-K-S(LF)(SN)')
part(0,'OLED','J3','MC042GW OLED 72x40',{1:G,2:V,3:'I2C_SCL',4:'I2C_SDA'},(187,146),mpn='Ronboe MC042GW, direct solder 4×2.54 mm')
part(0,'Dock','J4','BOTTOM DOCK POGO',{1:G,2:VD,3:'I2C_SDA',4:'I2C_SCL',5:'DOCK_GPIO'},(255,147))
r('R8','4.7k',V,'I2C_SDA',182,167)
r('R9','4.7k',V,'I2C_SCL',248,167)
part(0,'Pair','SW1','PAIR / DISCONNECT',{1:'PAIR_N',2:G},(186,183),mpn='C&K PTS645SM43SMTR92 LFS')
r('R10','10k',V,'PAIR_N',248,183)
c('C1','C','100nF','PAIR_N',187,197)
r('R11','10k',V,'ESP_EN',66,164)
c('C2','C','1uF X7R','ESP_EN',124,164)
r('R12','10k',V,'ESP_BOOT_N',66,180)
c('C3','C0805','10uF 10V X7R',V,125,180)
c('C4','C','100nF',V,65,195)
for j,n in enumerate(('ESP_BOOT_N','ESP_EN',G,'ESP_UART0_TX','ESP_UART0_RX'),1):
    part(0,'TP',f'TP{j}',n,{1:n},(39+51*((j-1)%3),212+12*((j-1)//3)))

# Input Schottky OR prevents upstream cross-feed; F1/F2 protect accessory/USB inputs.
for j,a in enumerate((VBUS,VD),1):
    f= 'USB_FUSED' if j==1 else 'DOCK_FUSED'
    passives(0,f'F{j}','Fuse','0.5A PTC',a,f,(49,246+(j-1)*13),(),'Bourns MF-PSMF050X-2')
    part(0,'Schottky',f'D{j}','SS14FL',{2:f,1:OR},(109,246+(j-1)*13),mpn='onsemi SS14FL')
part(0,'BQ24074','U3','BQ24074',{13:OR,4:G,6:'CHG_500_EN',5:'CHG_MODE_EN2',1:'BAT_NTC',12:'CHG_ILIM',8:G,17:G,10:SYS,11:SYS,2:BAT,3:BAT,16:'CHG_ISET'},(183,246),mpn='TI BQ24074RGTR')
r('R13','2.7k 1%','CHG_ILIM',G,161,269)
r('R14','4.42k 1% (~200mA)','CHG_ISET',G,217,269)
r('R15','100k','CHG_500_EN',G,161,282)
r('R16','100k','CHG_MODE_EN2',G,217,282)
# TS resistor is DNP; optional two-wire protected pack only if a thermistor is otherwise provided.
r('R17','10k NTC sim (DNP)','BAT_NTC',G,363,168,dnp=True)
c('C5','C0603','1uF 16V X7R',OR,51,278)
c('C6','C0805','10uF 10V X7R',BAT,109,278)
c('C7','C0805','10uF 10V X7R',SYS,272,224)
r('R18','330k 1%',BAT,'VBAT_ADC',335,184)
r('R19','220k 1%','VBAT_ADC',G,372,197)
c('C8','C','100nF','VBAT_ADC',325,197)
part(0,'TPS63070','U4','TPS63070',{12:SYS,13:SYS,14:SYS,1:SYS,15:G,3:'BUCK_VAUX',4:G,10:G,11:'BUCK_L1',9:'BUCK_L2',7:V,8:V,5:'BUCK_FB'},(331,243),mpn='TI TPS63070RNMR')
passives(0,'L1','L','1.5uH 4.6A Isat','BUCK_L1','BUCK_L2',(330,219),(),'Coilcraft XFL4020-152MEC')
r('R20','316k 1%',V,'BUCK_FB',326,263,mpn='YAGEO RC0402FR-07316KL')
r('R21','100k 1%','BUCK_FB',G,375,263)
c('C9','C','100nF','BUCK_VAUX',263,239)
c('C10','C0603','10uF 16V X5R',SYS,269,253,'Taiyo Yuden EMK107BBJ106MA-T')
c('C11','C0805','10uF 25V X7S',SYS,269,268,'Murata GRM21BC71E106ME11L')
c('C12','C0603','10uF 16V X5R',V,269,282,'Taiyo Yuden EMK107BBJ106MA-T')
for j,(x,y) in enumerate([(322,278),(376,278),(376,225)],13):
    c(f'C{j}','C0805','22uF 16V X6S',V,x,y,'Murata GRM21BC81C226ME44L')
for i,(n,x,y) in enumerate([(G,135,225),(OR,171,225),(VBUS,207,225),(VD,241,225)],1):
    part(0,'Flag',f'#FLG0{i}','PWR_FLAG',{1:n},(x,y))

for i in range(1,5):
    def n(s): return f'C{i}_{s}'
    v=f'CH{i}_3V3'; tx=f'CH{i}_TX'; en=f'CH{i}_EN'
    def pas(ref,key,value,a,b,sch,mpn='',dnp=False):
        passives(i,f'{ref[0]}{i*100+int(ref[1:])}',key,value,a,b,sch,(),mpn,dnp)
    pas('R1','R','100k',en,G,(62,57))
    pas('R2','R','47k',tx,V,(113,57))
    pas('C9','C','1uF X7R',V,G,(42,72))
    pas('C10','C','1nF C0G',n('SW_CT'),G,(98,72))
    pas('C11','C','100nF',v,G,(251,57))
    part(i,'TPS22918',f'U{i*100+1}','TPS22918',{1:V,2:G,3:en,4:n('SW_CT'),5:v,6:v},(59,40),mpn='TI TPS22918DBVR')
    part(i,'LVC1G125',f'U{i*100+2}','SN74LVC1G125',{1:G,2:tx,3:G,4:n('RXD1'),5:v},(204,40),mpn='TI SN74LVC1G125DBVR')
    part(i,'CH582F',f'U{i*100}','CH582F',{3:n('VDCI'),4:n('VDCI'),5:v,6:n('RXD1'),8:n('TCK'),9:n('TIO'),12:n('USB_DP'),13:n('USB_DM'),16:n('RST'),17:n('BOOT'),18:n('XMO'),19:n('XMI'),20:n('VINTA'),21:n('RF_IN'),22:n('VDCI'),29:G},(79,113),mpn='WCH CH582F')
    part(i,'Crystal',f'Y{i*100}','32MHz CL=9pF',{1:n('XMI'),2:G,3:n('XMO'),4:G},(187,114),mpn='LIMING 3225-32-9-10-10/A')
    for j,(value,a,pos) in enumerate([('100nF X7R',v,(44,163)),('1uF X7R',n('VDCI'),(95,163)),('1uF X7R',n('VINTA'),(144,163)),('12pF C0G',n('XMI'),(167,138)),('12pF C0G',n('XMO'),(211,138)),('100nF X7R',n('VDCI'),(44,175))],1):
        # CH582 has programmable internal crystal load capacitors. The external
        # pads are tuning options only; populating 12 pF on both sides would
        # overload the selected 9 pF crystal even at the smallest internal code.
        pas(f'C{j}','C',value,a,G,pos,dnp=j in (4,5))
    pas('C12','C','1uF X7R',v,G,(95,175))
    pas('R3','R','10k',v,n('BOOT'),(143,175))
    pas('R4','R','0R',n('RF_IN'),n('RF_OUT'),(48,193))
    pas('C7','C','DNP tune',n('RF_IN'),G,(47,204),dnp=True)
    pas('C8','C','DNP tune',n('RF_OUT'),G,(98,204),dnp=True)
    part(i,'UFL',f'J{i*100+1}','U.FL-R-SMT-1',{1:n('RF_OUT'),2:G},(100,193),mpn='Hirose U.FL-R-SMT-1(10)')
    part(i,'ISP',f'J{i*100}','CH582F ISP / DEBUG',{1:G,2:v,3:n('RST'),4:n('BOOT'),5:n('TCK'),6:n('TIO'),7:n('USB_DP'),8:n('USB_DM')},(242,174))

# On-board mechanical refs retained in XML for PCB parity (no electrical pins).
part(0,'Mount','H1','M2.5 LOCATOR / 2.7mm NPTH',{},(56,310))
part(0,'Mount','H2','M2.5 LOCATOR / 2.7mm NPTH',{},(122,310))

VIRTUAL = {'Flag','Dock','ISP','TP','Mount'}
assert len({p.ref for p in P}) == len(P)
for p in P:
    pins={i for i,_,_ in S[p.symbol].left + S[p.symbol].right}
    assert set(p.nets) <= pins, (p.ref,p.nets.keys()-pins)
