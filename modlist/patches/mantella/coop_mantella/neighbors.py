"""NPCs know the people of their town. Written for Mantella 0.14.

An NPC's life story names some of the people around them and says nothing of the others. Asked about those, the model made
something up: Riverwood's Frodnar had never heard of Sven, and his mother called the town's drunk a quiet lad. Now the
people of the NPC's town follow the life story, with what everybody there knows: man or woman, work, family.
neighbors.json comes from the game's own files (tools/npc_neighbors.py).

Mantella leaves out an NPC's memories when a prompt gets too long. The list never costs any: it only goes in where there
is room left for it, and in a city with less room it is the closest and best known thirty.
"""
import json
import logging
from pathlib import Path

from src.conversation.context import Context

log = logging.getLogger("Mantella")
SIZES = (1000, 30)   # people of a town: all of them, or else the closest


def neighbors(them: list[tuple[str, str]], towns: dict, most: int) -> str:
    """What the NPCs, as (base id, name), know about the people around them. Those who are in the talk have their life stories."""
    ids = {base[-6:].lstrip("0").upper(): name for base, name in them if len(base) <= 6 or not base[:-6].strip("0")}
    out = []
    for town, people in towns.items():
        here = [i for i in people if i in ids]
        if not here:
            continue
        close = {n for i in here for n in people[i][2]}
        others = sorted((i for i in people if i not in ids), key=lambda i: i not in close)   # otherwise as in the file: best known first
        listed = "; ".join(people[i][1] for i in others[:most])
        more = " Others live there too." if len(others) > most else ""
        if listed:
            out.append(f"People in {town} whom {' and '.join(ids[i] for i in here)} know{'s' if len(here) == 1 else ''}: {listed}.{more}")
    return "\n".join(out)


def apply() -> None:
    towns = json.loads(Path(__file__).with_suffix(".json").read_text(encoding="ascii"))
    fill, bios_text = Context.generate_system_message, Context._Context__get_bios_text

    def generate_system_message(self, prompt, actions_for_prompt):
        filled = fill(self, prompt, actions_for_prompt)
        try:
            people = self.npcs_in_conversation.get_non_player_characters()
            bios, told = bios_text(self), ""
            for most in SIZES if bios.strip() and bios in filled else ():
                told = neighbors([(str(c.base_id), c.name) for c in people], towns, most)
                longer = filled.replace(bios, f"{bios}\n\n{told}", 1)
                if told and not self._Context__client.is_too_long(longer, self.TOKEN_LIMIT_PERCENT):
                    return longer
            if told:
                log.info("No room in the prompt for the people of the town")
        except Exception as e:
            log.warning(f"The NPC doesn't know the people of the town ({type(e).__name__}: {e})")
        return filled

    Context.generate_system_message = generate_system_message
