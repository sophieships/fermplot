"""Measurements and targets reported independently by process controllers."""

from app.db.seeds.balance_metrics import SeedMetric


def _signal(code: str, name: str, unit: str, aliases: str, kind: str | None = None) -> SeedMetric:
    row: SeedMetric = {
        "code": code,
        "name": name,
        "description": f"{name} ({unit})",
        "measurement_category": "process_variable",
        "is_timeseries": True,
        "alternative_names": [f"{name} ({unit})", *aliases.split("|")],
    }
    if kind is not None:
        row["quantity_kind"] = kind
    return row


_ADDITIVES = (
    ("acid", "Säure", "ácido"),
    ("base", "Laugen", "base"),
    ("antifoam", "Antischaum", "antiespumante"),
)

PROCESS_SIGNALS = [
    _signal(
        "dilution_rate",
        "Dilution rate",
        "1/h",
        "D|Verdünnungsrate|Taux de dilution|Tasa de dilución",
    ),
    _signal(
        "reactor_flow",
        "Reactor volume flow",
        "L/h",
        "Reactor flow|Reactor flow rate|Reaktorvolumenstrom|Caudal del reactor|Flow",
    ),
    _signal(
        "stirrer_torque",
        "Stirrer torque",
        "N·m",
        "Torque|Torque (N.m)|Agitator torque|Drehmoment|Couple agitateur|Par del agitador",
    ),
    _signal(
        "stirrer_power",
        "Stirrer power",
        "W",
        "Agitator power|Impeller power|Rührleistung|Potencia del agitador",
    ),
    _signal(
        "stirrer_power_density",
        "Stirrer power per volume",
        "W/L",
        "Agitator power per volume|Power per volume|P/V|Volumetric power input|"
        "Volumenspezifische Rührleistung|"
        "Potencia por volumen",
    ),
    _signal(
        "vessel_pressure",
        "Vessel pressure",
        "kPa",
        "Head pressure|Headspace pressure|Reactor pressure|Kopfdruck|Reaktordruck|Pression de cuve|"
        "Presión del reactor",
    ),
    _signal(
        "conductivity",
        "Conductivity",
        "mS/cm",
        "Electrical conductivity|Leitfähigkeit|Conductivité|Conductividad",
    ),
    _signal(
        "redox_potential",
        "Redox potential",
        "mV",
        "Redox|ORP|Oxidation reduction potential|Redoxpotential|Potentiel redox|Potencial redox",
    ),
    _signal(
        "permittivity",
        "Permittivity",
        "pF/cm",
        "Capacitance|Dielectric permittivity|Permittivität|Permittivité|Permitividad",
    ),
    _signal("turbidity", "Turbidity", "NTU", "Trübung|Turbidité|Turbidez"),
    _signal(
        "jacket_temperature",
        "Jacket temperature",
        "C",
        "Jacket temp|JacketTemp|Manteltemperatur|Température de double enveloppe|"
        "Temperatura de la camisa",
    ),
    _signal(
        "exhaust_humidity",
        "Exhaust relative humidity",
        "%",
        "Off-gas relative humidity|Exhaust RH|Offgas RH|Relative Abluftfeuchte|"
        "Humedad relativa del gas de salida",
    ),
    _signal(
        "back_pressure_setpoint",
        "Back pressure setpoint",
        "kPa",
        "Back-pressure setpoint|Backpressure setpoint|Backpressure SP|"
        "Back pressure SP|Back-pressure SP|Backpressure.SP|Gegendruck Soll|SP contrapresión",
    ),
    _signal(
        "ph_setpoint",
        "pH setpoint",
        "pH",
        "pH SP|pH.SP|SP pH|pH set point|pH Soll|SP de pH|pH_SP|pH1.SP|pH2.SP|pH3.SP",
    ),
    _signal(
        "do_setpoint",
        "Dissolved oxygen setpoint",
        "%",
        "DO setpoint|DO SP|DO.SP|DOT SP|DO set point|Dissolved oxygen SP|DO Soll|"
        "DO_SP|SP de oxígeno disuelto|DOT.SP|DO1.SP|DO2.SP|DO3.SP",
    ),
    _signal(
        "temperature_setpoint",
        "Temperature setpoint",
        "C",
        "Temperature SP|Temperature.SP|"
        "Temp SP|Temp setpoint|T SP|Temperature set point|Temperatur Soll|"
        "SP de temperatura|Temperature_SP|Temp.SP|T1.SP|T2.SP|T3.SP",
    ),
    _signal(
        "agitation_setpoint",
        "Agitation setpoint",
        "RPM",
        "Agitation SP|Agitation.SP|"
        "Stirrer speed setpoint|Stirrer speed SP|RPM SP|N SP|Agitator speed setpoint|Drehzahl Soll|"
        "SP de agitación|Agitation_SP|N1.SP|N2.SP|N3.SP",
    ),
    *[
        _signal(
            f"{name}_volume_added",
            f"{name.title()} volume added",
            "mL",
            f"{name} volume pumped|Total {name} added|{name} added volume|"
            f"{de}volumen dosiert|Volumen de {es} añadido",
            "cumulative_volume_delivered",
        )
        for name, de, es in _ADDITIVES
    ],
    *[
        _signal(
            f"{name}_pump_rate",
            f"{name.title()} pump rate",
            "mL/h",
            f"{name} flow|{name} flow rate|{name} addition rate|{de}fluss|Caudal de {es}",
            "vessel_volume_feed_rate",
        )
        for name, de, es in _ADDITIVES
    ],
]
