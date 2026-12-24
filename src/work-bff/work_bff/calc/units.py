"""Unit conversion with exact factors.

Every unit is a ratio of two decimals to the base unit of its dimension (metre, kilogram, square
metre, cubic metre, second, metre per second, joule, watt, pascal, bit; kelvin for temperatures),
so 1 km/h is 1000/3600 m/s and nothing is rounded before the result. Symbols are read as written
(`MB` is not `Mb`), names in German and English without regard to case. A name that stands for
several units (gallon, ton, Pfund, horsepower, KB …) is refused with the choices.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal, DecimalException, Inexact
from typing import Any

from work_bff.calc.numbers import CalcError, context, written


@dataclass(frozen=True, slots=True)
class Unit:
    symbol: str
    dimension: str
    over: Decimal
    under: Decimal = Decimal(1)
    # Added before the factor: the zero of a temperature scale.
    offset: Decimal = Decimal(0)


# symbol: (factor, or (over, under), or (over, under, offset); further symbols; names)
_Row = tuple[str | tuple[str, ...], str, str]
_UNITS: dict[str, dict[str, _Row]] = {
    "length": {
        "nm": ("1E-9", "", "nanometer|nanometre|nanometers|nanometres"),
        "µm": ("1E-6", "um", "mikrometer|micrometer|micrometre|micrometers|micrometres"),
        "mm": ("0.001", "", "millimeter|millimetre|millimeters|millimetres"),
        "cm": ("0.01", "", "zentimeter|centimeter|centimetre|centimeters|centimetres"),
        "dm": ("0.1", "", "dezimeter|decimeter|decimetre"),
        "m": ("1", "", "meter|metre|meters|metres"),
        "km": ("1000", "", "kilometer|kilometre|kilometers|kilometres"),
        "in": ("0.0254", '"', "inch|inches|zoll"),
        "ft": ("0.3048", "'", "foot|feet|fuß"),
        "yd": ("0.9144", "", "yard|yards"),
        "mi": ("1609.344", "", "mile|miles|meile|meilen|statute mile|landmeile"),
        "sm": ("1852", "nmi", "nautical mile|nautical miles|seemeile|seemeilen"),
    },
    "mass": {
        "µg": ("1E-9", "ug", "mikrogramm|microgram|micrograms"),
        "mg": ("1E-6", "", "milligramm|milligram|milligrams"),
        "g": ("0.001", "", "gramm|gram|grams"),
        "kg": ("1", "", "kilogramm|kilogram|kilograms|kilo|kilos"),
        "t": ("1000", "", "tonne|tonnen|tonnes|metric ton|metric tons"),
        "lb": ("0.45359237", "lbs", "pound|pounds|englisches pfund"),
        "oz": ("0.028349523125", "", "avoirdupois ounce"),
        "oz t": ("0.0311034768", "ozt", "troy ounce|troy ounces|feinunze|feinunzen"),
        "short ton": ("907.18474", "", "us ton|short tons"),
        "long ton": ("1016.0469088", "", "imperial ton|long tons"),
        "metrisches Pfund": ("0.5", "", "metric pound"),
        "ct": ("0.0002", "", "karat|metric carat|carat|carats"),
    },
    "area": {
        "mm²": ("1E-6", "", "quadratmillimeter|square millimeter|square millimetre"),
        "cm²": ("0.0001", "qcm", "quadratzentimeter|square centimeter|square centimetre"),
        "dm²": ("0.01", "", "quadratdezimeter|square decimeter|square decimetre"),
        "m²": ("1", "qm", "quadratmeter|square meter|square metre|square meters|square metres"),
        "a": ("100", "", "ar|are|ares"),
        "ha": ("10000", "", "hektar|hectare|hectares"),
        "km²": ("1000000", "qkm", "quadratkilometer|square kilometer|square kilometre"),
        "in²": ("0.00064516", "sq in", "square inch|square inches|quadratzoll"),
        "ft²": ("0.09290304", "sq ft", "square foot|square feet|quadratfuß"),
        "yd²": ("0.83612736", "sq yd", "square yard|square yards"),
        "ac": ("4046.8564224", "", "acre|acres|international acre"),
        "mi²": ("2589988.110336", "sq mi", "square mile|square miles|quadratmeile"),
    },
    "volume": {
        "mm³": ("1E-9", "", "kubikmillimeter|cubic millimeter|cubic millimetre"),
        "cm³": ("1E-6", "ccm|cc", "kubikzentimeter|cubic centimeter|cubic centimetre"),
        "dm³": ("0.001", "", "kubikdezimeter|cubic decimeter|cubic decimetre"),
        "m³": ("1", "cbm", "kubikmeter|cubic meter|cubic metre|cubic meters|cubic metres"),
        "ml": ("1E-6", "mL", "milliliter|millilitre|milliliters|millilitres"),
        "cl": ("1E-5", "cL", "zentiliter|centiliter|centilitre"),
        "dl": ("0.0001", "dL", "deziliter|deciliter|decilitre"),
        "l": ("0.001", "L", "liter|litre|liters|litres"),
        "hl": ("0.1", "hL", "hektoliter|hectoliter|hectolitre"),
        "in³": ("0.000016387064", "cu in", "cubic inch|cubic inches|kubikzoll"),
        "ft³": ("0.028316846592", "cu ft", "cubic foot|cubic feet|kubikfuß"),
        "US gal": ("0.003785411784", "", "us gallon|us gallons|us-gallone|us-gallonen"),
        "imp gal": ("0.00454609", "", "imperial gallon|imperial gallons|britische gallone"),
        "US pt": ("0.000473176473", "", "us pint|us pints"),
        "imp pt": ("0.00056826125", "", "imperial pint|imperial pints|britisches pint"),
        "US fl oz": ("0.0000295735295625", "", "us fluid ounce|us fluid ounces"),
        "imp fl oz": ("0.0000284130625", "", "imperial fluid ounce|imperial fluid ounces"),
        "bbl": ("0.158987294928", "", "oil barrel|oil barrels|ölbarrel|barrel öl"),
    },
    "temperature": {
        "K": ("1", "", "kelvin"),
        "°C": (("1", "1", "273.15"), "C", "celsius|grad celsius|degree celsius|degrees celsius"),
        "°F": (("5", "9", "459.67"), "F", "fahrenheit|grad fahrenheit|degrees fahrenheit"),
        "°R": (("5", "9"), "", "rankine"),
    },
    "time": {
        "ns": ("1E-9", "", "nanosekunde|nanosekunden|nanosecond|nanoseconds"),
        "µs": ("1E-6", "us", "mikrosekunde|mikrosekunden|microsecond|microseconds"),
        "ms": ("0.001", "", "millisekunde|millisekunden|millisecond|milliseconds"),
        "s": ("1", "sec|sek", "sekunde|sekunden|second|seconds"),
        "min": ("60", "", "minute|minuten|minutes"),
        "h": ("3600", "hr|std", "stunde|stunden|hour|hours"),
        "d": ("86400", "", "tag|tage|tagen|day|days"),
        "wk": ("604800", "", "woche|wochen|week|weeks"),
    },
    "speed": {
        "m/s": ("1", "mps", "meter pro sekunde|metre per second|meters per second"),
        "km/h": (("1000", "3600"), "kmh|kph", "kilometer pro stunde|kilometers per hour"),
        "mph": (("1609.344", "3600"), "mi/h", "meilen pro stunde|miles per hour"),
        "kn": (("1852", "3600"), "", "knoten|knot|knots"),
        "ft/s": ("0.3048", "fps", "feet per second|fuß pro sekunde"),
    },
    "energy": {
        "J": ("1", "", "joule|joules"),
        "kJ": ("1000", "", "kilojoule|kilojoules"),
        "MJ": ("1000000", "", "megajoule|megajoules"),
        "GJ": ("1000000000", "", "gigajoule|gigajoules"),
        "Wh": ("3600", "", "wattstunde|wattstunden|watt hour|watt hours"),
        "kWh": ("3600000", "", "kilowattstunde|kilowattstunden|kilowatt hour|kilowatt hours"),
        "MWh": ("3600000000", "", "megawattstunde|megawattstunden|megawatt hour|megawatt hours"),
        "GWh": ("3600000000000", "", "gigawattstunde|gigawattstunden|gigawatt hour"),
        "cal": ("4.184", "", "thermochemical calorie|thermochemische kalorie"),
        "kcal": ("4184", "", "kilokalorie|kilokalorien|kilocalorie|kilocalories"),
        "eV": ("1.602176634E-19", "", "elektronenvolt|electronvolt|electronvolts"),
        "BTU": ("1055.05585262", "Btu", "british thermal unit|british thermal units"),
    },
    "power": {
        "mW": ("0.001", "", "milliwatt|milliwatts"),
        "W": ("1", "", "watt|watts"),
        "kW": ("1000", "", "kilowatt|kilowatts"),
        "MW": ("1000000", "", "megawatt|megawatts"),
        "GW": ("1000000000", "", "gigawatt|gigawatts"),
        "PS": ("735.49875", "", "pferdestärke|pferdestärken|metric horsepower"),
        "hp (mechanical)": ("745.69987158227022", "", "mechanical horsepower|imperial horsepower"),
    },
    "pressure": {
        "Pa": ("1", "", "pascal"),
        "hPa": ("100", "", "hektopascal|hectopascal"),
        "kPa": ("1000", "", "kilopascal"),
        "MPa": ("1000000", "", "megapascal"),
        "mbar": ("100", "", "millibar"),
        "bar": ("100000", "", ""),
        "atm": ("101325", "", "atmosphere|standard atmosphere|physikalische atmosphäre"),
        "Torr": (("101325", "760"), "", ""),
        "mmHg": ("133.322387415", "", "millimeter quecksilbersäule|millimeters of mercury"),
        "psi": (("4.4482216152605", "0.00064516"), "", "pound per square inch"),
    },
    "data size": {
        "bit": ("1", "", "bits"),
        "kbit": ("1000", "", "kilobit|kilobits"),
        "Mbit": ("1000000", "Mb", "megabit|megabits"),
        "Gbit": ("1000000000", "Gb", "gigabit|gigabits"),
        "Tbit": ("1000000000000", "Tb", "terabit|terabits"),
        "B": ("8", "", "byte|bytes"),
        "kB": ("8000", "", "kilobyte|kilobytes"),
        "MB": ("8000000", "", "megabyte|megabytes"),
        "GB": ("8000000000", "", "gigabyte|gigabytes"),
        "TB": ("8000000000000", "", "terabyte|terabytes"),
        "PB": ("8000000000000000", "", "petabyte|petabytes"),
        "KiB": ("8192", "", "kibibyte|kibibytes"),
        "MiB": ("8388608", "", "mebibyte|mebibytes"),
        "GiB": ("8589934592", "", "gibibyte|gibibytes"),
        "TiB": ("8796093022208", "", "tebibyte|tebibytes"),
        "PiB": ("9007199254740992", "", "pebibyte|pebibytes"),
    },
}
# Names that stand for several units, with what to write instead.
_AMBIGUOUS: dict[str, str] = {
    **dict.fromkeys(("gal", "gallon", "gallons", "gallone", "gallonen"), "US gal, imp gal"),
    **dict.fromkeys(("pt", "pint", "pints"), "US pt, imp pt"),
    **dict.fromkeys(("fl oz", "fluid ounce", "fluid ounces"), "US fl oz, imp fl oz"),
    **dict.fromkeys(("ounce", "ounces", "unze", "unzen"), "oz, oz t, US fl oz, imp fl oz"),
    **dict.fromkeys(("ton", "tons"), "t (1000 kg), short ton, long ton"),
    **dict.fromkeys(("pfund",), "metrisches Pfund (500 g), lb (453.59237 g)"),
    **dict.fromkeys(("zentner", "ztr", "ctr"), "kg (50 kg in Germany, 100 kg in Austria)"),
    **dict.fromkeys(("barrel", "barrels", "fass"), "bbl (oil barrel, 158.987294928 l)"),
    **dict.fromkeys(("calorie", "calories", "kalorie", "kalorien"), "cal, kcal"),
    **dict.fromkeys(("hp", "horsepower"), "PS (metric), hp (mechanical)"),
    **dict.fromkeys(("KB", "Kb", "kb"), "kB (1000 bytes), KiB (1024 bytes), kbit"),
    **dict.fromkeys(("mb", "gb", "tb"), "MB or Mbit, GB or Gbit, TB or Tbit"),
    **dict.fromkeys(("b",), "bit, B (byte)"),
    **dict.fromkeys(
        ("month", "months", "monat", "monate", "year", "years", "jahr", "jahre"),
        "days; for calendar months and years use date_calculate",
    ),
    **dict.fromkeys(("grad", "degree", "degrees", "°"), "°C, °F, K"),
}
_SUPERSCRIPT = str.maketrans({"μ": "µ", "²": "2", "³": "3"})


def _key(text: str) -> str:
    return " ".join(text.translate(_SUPERSCRIPT).replace("^", "").split())


def _tables() -> tuple[dict[str, Unit], dict[str, Unit]]:
    symbols: dict[str, Unit] = {}
    names: dict[str, Unit] = {}
    for dimension, rows in _UNITS.items():
        for symbol, (factor, more, named) in rows.items():
            parts = (factor,) if isinstance(factor, str) else factor
            unit = Unit(symbol, dimension, *(Decimal(part) for part in parts))
            for text in [symbol, *filter(None, more.split("|"))]:
                if symbols.setdefault(_key(text), unit) is not unit:
                    raise ValueError(f"two units share the symbol {text}")
            for text in filter(None, named.split("|")):
                if names.setdefault(_key(text).casefold(), unit) is not unit:
                    raise ValueError(f"two units share the name {text}")
    return symbols, names


_SYMBOLS, _NAMES = _tables()


def unit(value: object, name: str) -> Unit:
    if not isinstance(value, str) or not 0 < len(value.strip()) <= 60:
        raise CalcError("invalid_argument", f"{name} must be the name or symbol of a unit.")
    key = _key(value)
    found = _SYMBOLS.get(key) or _NAMES.get(key.casefold())
    if found is not None:
        return found
    choices = _AMBIGUOUS.get(key) or _AMBIGUOUS.get(key.casefold())
    if choices is not None:
        raise CalcError("ambiguous_unit", f"{key!r} stands for several units. Use: {choices}.")
    raise CalcError("unknown_unit", f"{key!r} is not a known unit. Symbols are case-sensitive.")


def convert(value: Decimal, source: Unit, target: Unit) -> dict[str, Any]:
    if source.dimension != target.dimension:
        raise CalcError(
            "incompatible_units",
            f"{source.symbol} is a unit of {source.dimension}, {target.symbol} of "
            f"{target.dimension}.",
        )
    arithmetic = context()
    try:
        shifted = arithmetic.add(value, source.offset)
        if source.dimension == "temperature" and shifted < 0:
            raise CalcError("out_of_range", "The temperature is below absolute zero.")
        over = arithmetic.multiply(arithmetic.multiply(shifted, source.over), target.under)
        under = arithmetic.multiply(source.under, target.over)
        result = arithmetic.subtract(arithmetic.divide(over, under), target.offset)
    except DecimalException:
        raise CalcError("out_of_range", "The result is too large or too small.") from None
    exact = not arithmetic.flags[Inexact]
    return {
        "result": {"value": written(result, exact=exact), "unit": target.symbol},
        "input": {"value": written(value), "unit": source.symbol, "to": target.symbol},
        "dimension": source.dimension,
        "exact": exact,
    }
