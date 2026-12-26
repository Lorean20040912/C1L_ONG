"""Denumiri tipice din facturile din Moldova (română și rusă): felul rândului după regulile SNC / Codul fiscal."""

from decimal import Decimal

import pytest

from app.ai.classify import classify

CASES = """
Servicii de curățenie a oficiului, noiembrie|4500|0|S
Abonament internet 100 Mbps|350|0|S
Energie electrică, kWh|2.85|0|S
Gaze naturale|8.9|0|S
Apă potabilă și canalizare|25|0|S
Servicii telefonie mobilă|200|0|S
Chirie spațiu comercial, decembrie|15000|0|S
Arenda depozit|9000|0|S
Servicii de pază|6000|0|S
Transport marfă Chișinău–Bălți|2500|0|S
Servicii de consultanță juridică|5000|0|S
Audit financiar anul 2025|30000|0|S
Servicii de contabilitate|3000|0|S
Reparația autoturismului|4200|0|S
Deservire tehnică ascensor|1500|0|S
Instruire personal, curs Excel|2000|0|S
Cazare hotel 2 nopți|1800|0|S
Bilet avion Chișinău–Viena|3500|0|S
Publicitate Facebook|1200|0|S
Licență Microsoft 365, abonament anual|2400|0|S
Comision bancar|50|0|S
Servicii poștale|80|0|S
Dezinsecție și deratizare|900|0|S
Evacuarea deșeurilor|450|0|S
Elaborare site web|25000|0|S
Mentenanța software 1C|3000|0|S
Asigurare auto CASCO|8000|0|S
Montarea aparatelor de aer condiționat|1500|0|S
Услуги по уборке помещений|3000|0|S
Аренда офиса за ноябрь|12000|0|S
Транспортные услуги|1500|0|S
Ремонт принтера|600|0|S
Услуги связи|300|0|S
Laptop Lenovo ThinkPad E14|18000|0|F
Laptop HP 250 G9|9500|0|L
Autoturism Dacia Logan|180000|0|F
Imprimantă multifuncțională Canon|4500|0|L
Imprimantă industrială Zebra|25000|0|F
Server Dell PowerEdge|60000|0|F
Monitor Samsung 27"|3200|0|L
Calculator de birou i5|13500|0|F
Frigider Atlant|7500|0|L
Aparat de aer condiționat 12000 BTU|11000|0|L
Aparat de aer condiționat industrial|45000|0|F
Masă de birou|1800|0|L
Scaun ergonomic|1500|0|L
Dulap metalic pentru documente|4000|0|L
Telefon mobil Samsung Galaxy|8000|0|L
Proiector Epson|9000|0|L
Generator electric 5 kW|22000|0|F
Mașină de spălat vase industrială|38000|0|F
Strung CNC|350000|0|F
Tractor MTZ-82|400000|0|F
Camion frigorific|650000|0|F
Ноутбук Asus|14000|0|F
Стул офисный|900|0|L
Принтер HP LaserJet|5000|0|L
Bormașină Bosch|2500|0|L
Set de chei|600|0|L
Scară din aluminiu|2100|0|L
Aspirator|3000|0|L
Cafetieră|2800|0|L
Hârtie A4 80 g/m²|85|0|M
Pix albastru|5|0|M
Toner pentru imprimantă HP|900|0|M
Cartuș cerneală Canon|450|0|M
Detergent pentru vase 5 l|120|0|M
Hârtie igienică 24 role|180|0|M
Benzină A95|26|0|M
Motorină|24|0|M
Ulei de motor 5W-30|250|0|M
Vopsea lavabilă albă 10 l|537|0|M
Ciment M400, sac 50 kg|110|0|M
Cablu electric VVG 3x2,5|27|0|M
Bec LED E27|35|0|M
Baterii AA|20|0|M
Dosare cu inel|30|0|M
Plicuri C4|3|0|M
Săpun lichid|45|0|M
Saci menajeri 120 l|60|0|M
Mănuși de protecție|25|0|M
Șuruburi autofiletante, set|80|0|M
Anvelope de iarnă 205/55 R16|1500|0|M
Bumagă A4|80|0|M
Бумага офисная А4|85|0|M
Бензин А-95|26|0|M
Моющее средство|90|0|M
Картридж для принтера|700|0|M
Ручка шариковая|6|0|M
Lapte 2,5% 1 l|15.8|1|G
Zahăr tos 1 kg|17|1|G
Ulei de floarea-soarelui 1 l|38|1|G
Pâine albă 500 g|10|1|G
Cafea boabe 1 kg|357|1|G
Ciocolată cu lapte 90 g|22|1|G
Apă minerală 0,5 l|7|1|G
Bere 0,5 l|18|1|G
Vin roșu sec 0,75 l|95|1|G
Țigări|60|1|G
Detergent rufe 3 kg|150|1|G
Hârtie igienică 8 role|60|1|G
Pix albastru|5|1|G
Laptop Acer Aspire|9000|1|G
Telefon mobil Xiaomi|4000|1|G
Televizor LG 55"|15000|1|G
Ciment M400, sac 50 kg|110|1|G
Молоко 3,2%|18|1|G
Сахар|17|1|G
Хлеб|9|1|G
"""

K = {"S": "service", "F": "fixed_asset", "L": "low_value_item", "M": "material", "G": "goods"}
ROWS = [line.split("|") for line in CASES.strip().splitlines()]


@pytest.mark.parametrize(("name", "price", "trade", "kind"), ROWS)
def test_felul_randului(name, price, trade, kind):
    # firma de comerț: 10 bucăți (cantitate de revânzare); altfel una
    d = classify(name, Decimal(price), threshold=Decimal(12000), trade=trade == "1", has_quantity=True,
                 quantity=Decimal(10 if trade == "1" else 1))  # fmt: skip
    assert d.kind == K[kind], d.reason
