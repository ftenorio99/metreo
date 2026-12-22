"""`ArgumentParser` com a ajuda e os erros de uso em português (SPEC-5, "Ajuda e erros de uso").

Nenhuma mensagem de erro repete o que foi digitado: um argumento ou o nome de uma opção
desconhecida podem conter uma chave. Do texto original do `argparse` só são aproveitados
nomes de opções declaradas no próprio parser.
"""

import argparse
import re
import sys
from typing import NoReturn

_TITLES = {"positional arguments": "argumentos posicionais", "options": "opções"}
_GENERIC = "argumentos inválidos; use --help para ver os aceitos"
_UNKNOWN_CHOICE = "comando ou ação desconhecidos; escolha um dos listados no uso"
_UNRECOGNIZED = "argumento não reconhecido; use --help para ver os aceitos"


class HelpFormatter(argparse.RawDescriptionHelpFormatter):
    """Ajuda com os textos fixos em português, preservando as quebras de linha do epílogo."""

    def add_usage(self, usage, actions, groups, prefix=None):
        # Só `None` é o prefixo padrão: o `argparse` passa "" ao montar o `prog` dos subparsers.
        super().add_usage(usage, actions, groups, "uso: " if prefix is None else prefix)

    def start_section(self, heading):
        super().start_section(_TITLES.get(heading, heading))


class ArgumentParser(argparse.ArgumentParser):
    """Parser da CLI. `add_subparsers` cria os subparsers com esta mesma classe."""

    def __init__(self, *args, add_help: bool = True, **kwargs) -> None:
        kwargs.setdefault("formatter_class", HelpFormatter)
        super().__init__(*args, add_help=False, **kwargs)
        if add_help:
            self.add_argument(
                "-h",
                "--help",
                action="help",
                default=argparse.SUPPRESS,
                help="mostra esta ajuda e encerra",
            )

    @property
    def missing_action(self) -> str:
        """Mensagem de erro para o subcomando chamado sem ação."""
        return f"falta uma ação; use '{self.prog} --help' para ver as disponíveis"

    def error(self, message: str) -> NoReturn:
        self.print_usage(sys.stderr)
        self.exit(2, f"{self.prog}: erro: {self._translate(message)}\n")

    def _translate(self, message: str) -> str:
        if message == self.missing_action:
            return message
        if re.match(r"argument [^:]+: invalid choice: ", message):
            return _UNKNOWN_CHOICE
        if message.startswith("unrecognized arguments: "):
            return _UNRECOGNIZED
        if found := re.match(r"argument (\S+): expected one argument\Z", message):
            if self._declared(found[1].split("/")):
                return f"a opção {found[1]} exige um valor"
        if found := re.match(r"argument (\S+): ignored explicit argument ", message):
            if self._declared(found[1].split("/")):
                return f"a opção {found[1]} não aceita valor"
        if found := re.match(r"the following arguments are required: (.+)\Z", message):
            if self._declared(found[1].split(", ")):
                return f"faltam argumentos obrigatórios: {found[1]}"
        return _GENERIC

    def _declared(self, names: list[str]) -> bool:
        declared = {option for action in self._actions for option in action.option_strings}
        return all(name in declared for name in names)
