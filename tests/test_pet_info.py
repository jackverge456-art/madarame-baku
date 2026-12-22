"""!pet info <pet>: stats, boosts and the hidden bonus of a pet you own. Only pets in your collection can be looked at.
Module: cogs/pets.py (pet_info_lines and Pets.pet_info). Instruction: "add a pet info command ... only allow people to
see pet info on pets they have in their inventory"."""
import types
import unittest

from cogs.pets import Pets, pet_info_lines
from config import PETS, PET_BONUS, PET_PAY_BOOST, pet_hidden_bonus, pet_max_level, pet_stats_at


def pet_of(rarity: str) -> str:
    return next(p for p, v in PETS.items() if v[2] == rarity)


class _DB:
    def __init__(self, owned, levels=None):
        self.owned, self.levels = owned, levels or {}

    async def pet_collection(self, guild_id, user_id):
        return dict(self.owned)

    async def pet_levels(self, guild_id, user_id):
        return dict(self.levels)


class _Ctx:
    def __init__(self, db):
        self.guild = types.SimpleNamespace(id=1)
        self.author = types.SimpleNamespace(id=2)
        self.bot = types.SimpleNamespace(db=db)
        self.sent = []

    async def send(self, content=None, **kwargs):
        self.sent.append((content, kwargs))


class PetInfoLinesTests(unittest.TestCase):
    def test_shows_stats_at_the_pets_level(self):
        pid = pet_of("Rare")
        text = "\n".join(pet_info_lines(pid, 10, 1, None))
        hp, atk = pet_stats_at("Rare", 10)
        self.assertIn(f"**Duel stats:** {hp} HP, +{atk} attack", text)
        self.assertIn(f"**Level:** 10/{pet_max_level('Rare')}", text)

    def test_level_is_clamped_to_the_rarity_max(self):
        pid = pet_of("Common")
        text = "\n".join(pet_info_lines(pid, 999, 1, None))
        self.assertIn(f"**Level:** {pet_max_level('Common')}/{pet_max_level('Common')}", text)

    def test_shows_the_pet_specific_boosts(self):
        pid = pet_of("Epic")
        command, hidden = pet_hidden_bonus(pid)
        chance, multiple = PET_BONUS["Epic"]
        text = "\n".join(pet_info_lines(pid, 1, 2, None))
        self.assertIn(f"{chance:.0%} chance on each `work` and `daily`", text)
        self.assertIn(f"up to {multiple:.0%} of the base rate", text)
        self.assertIn(f"+{PET_PAY_BOOST['Epic']:.0%} exploration and adventure pay", text)
        self.assertIn(f"+{hidden:.0%} of your `{command}` pay", text)
        self.assertIn("**Owned:** ×2", text)

    def test_pay_boost_notes_when_it_is_the_best_pet(self):
        pid = pet_of("Rare")
        self.assertIn("your best pet right now", "\n".join(pet_info_lines(pid, 1, 1, "Rare")))
        self.assertNotIn("your best pet right now", "\n".join(pet_info_lines(pid, 1, 1, "Legendary")))


class PetInfoCommandTests(unittest.IsolatedAsyncioTestCase):
    async def run_info(self, pid, owned, levels=None):
        db = _DB(owned, levels)
        ctx = _Ctx(db)
        cog = Pets(ctx.bot)
        await Pets.pet_info.callback(cog, ctx, name=PETS[pid][0])
        return ctx

    async def test_owned_pet_gets_an_embed(self):
        pid = pet_of("Uncommon")
        ctx = await self.run_info(pid, {pid: 1}, {pid: (4, 0, 0.0)})
        embed = ctx.sent[0][1]["embed"]
        self.assertIn("**Level:** 4/", embed.description)

    async def test_pet_you_do_not_own_is_refused(self):
        pid = pet_of("Uncommon")
        ctx = await self.run_info(pid, {})
        self.assertNotIn("embed", ctx.sent[0][1])
        self.assertIn("You don't own", ctx.sent[0][0])

    async def test_unknown_name_is_refused(self):
        db = _DB({})
        ctx = _Ctx(db)
        await Pets.pet_info.callback(Pets(ctx.bot), ctx, name="no such pet here")
        self.assertIn("No pet called", ctx.sent[0][0])


if __name__ == "__main__":
    unittest.main()
