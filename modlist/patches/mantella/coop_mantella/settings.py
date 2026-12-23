"""A % in a setting is simply a %. Written for Mantella 0.14.

Mantella's settings page writes a % into config.ini as it is, but Mantella reads that file by Python's rules for such
files: there a % begins the name of another setting, and a real one is written %%. So one "50%" in a prompt, and Mantella
stopped at its next start, before it could say why, until somebody took it out of the file. Now
- the page writes %%, by those rules, so a Mantella without this fix can read the file too
- %%, a lone % and "%(name)s" are all read as they are meant. A file that already stops Mantella works again as it is
"""
import configparser
import functools
import types

from src.config import config_loader
from src.config.config_file_writer import ConfigFileWriter


class JustPercent(configparser.Interpolation):
    def before_get(self, parser, section, option, value, defaults):
        return value.replace("%%", "%")


def apply() -> None:
    write, _ = ConfigFileWriter.escape_hash_symbols, config_loader.configparser.ConfigParser
    # every value goes through this one, except lists of choices, which have no %
    ConfigFileWriter.escape_hash_symbols = staticmethod(lambda text: write(text).replace("%", "%%"))
    config_loader.configparser = types.SimpleNamespace(ConfigParser=functools.partial(configparser.ConfigParser, interpolation=JustPercent()))
