"""Tests for high-level workflow coordinator tools."""

from unittest.mock import AsyncMock, MagicMock

import pytest
from mcp.server.fastmcp import FastMCP

from vgc_mcp.tools.workflow_tools import register_workflow_tools


@pytest.fixture
def mock_pokeapi():
    """Create a mock PokeAPI client."""
    return AsyncMock()


@pytest.fixture
def mock_smogon():
    """Create a mock Smogon client."""
    return AsyncMock()


@pytest.fixture
def mock_team_manager():
    """Create a mock team manager."""
    manager = MagicMock()
    manager.size = 0
    manager.team = MagicMock()
    return manager


@pytest.fixture
def mock_analyzer():
    """Create a mock analyzer."""
    return MagicMock()


@pytest.fixture
def tools(mock_pokeapi, mock_smogon, mock_team_manager, mock_analyzer):
    """Register workflow tools and return functions."""
    mcp = FastMCP("test")
    register_workflow_tools(mcp, mock_pokeapi, mock_smogon, mock_team_manager, mock_analyzer)
    return {t.name: t for t in mcp._tool_manager._tools.values()}


class TestFullTeamCheck:
    """Tests for full_team_check."""

    async def test_empty_team_no_paste(self, tools):
        """Test with no team and no paste."""
        fn = tools["full_team_check"].fn
        result = await fn()
        assert "error" in result or result.get("success") is False

    async def test_invalid_paste(self, tools):
        """Test with an empty paste."""
        fn = tools["full_team_check"].fn
        result = await fn(paste="")
        assert "error" in result or result.get("success") is False


FLUTTER_MANE = {
    "base_stats": {"hp": 55, "attack": 55, "defense": 55,
                   "special_attack": 135, "special_defense": 135, "speed": 135},
    "types": ["ghost", "fairy"],
}
INCINEROAR = {
    "base_stats": {"hp": 95, "attack": 115, "defense": 90,
                   "special_attack": 80, "special_defense": 90, "speed": 60},
    "types": ["fire", "dark"],
}


def _moonblast():
    from vgc_mcp_core.models.move import Move, MoveCategory
    return Move(name="moonblast", type="fairy", category=MoveCategory.SPECIAL,
                power=95, accuracy=100)


class TestQuickDamageCheck:
    """Tests for quick_damage_check — the one-call damage workflow."""

    async def test_happy_path_runs_real_damage_calc(self, tools, mock_pokeapi):
        mock_pokeapi.get_pokemon = AsyncMock(
            side_effect=lambda name: FLUTTER_MANE if "flutter" in name else INCINEROAR)
        mock_pokeapi.get_move = AsyncMock(return_value=_moonblast())
        mock_pokeapi.get_pokemon_abilities = AsyncMock(return_value=["Protosynthesis"])

        fn = tools["quick_damage_check"].fn
        result = await fn(attacker="flutter-mane", defender="incineroar", move="moonblast")
        assert result.get("success", True) is not False
        # 252 SpA Modest Moonblast into 0/0 Incineroar does real damage
        text = str(result)
        assert "%" in text or "percent" in text.lower()

    async def test_unknown_attacker_is_error(self, tools, mock_pokeapi):
        mock_pokeapi.get_pokemon = AsyncMock(return_value=None)
        mock_pokeapi.get_move = AsyncMock(return_value=_moonblast())
        fn = tools["quick_damage_check"].fn
        result = await fn(attacker="not-a-mon", defender="incineroar", move="moonblast")
        assert result["success"] is False

    async def test_unknown_move_is_error(self, tools, mock_pokeapi):
        mock_pokeapi.get_pokemon = AsyncMock(
            side_effect=lambda name: FLUTTER_MANE if "flutter" in name else INCINEROAR)
        mock_pokeapi.get_move = AsyncMock(return_value=None)
        fn = tools["quick_damage_check"].fn
        result = await fn(attacker="flutter-mane", defender="incineroar", move="fake-move")
        assert result["success"] is False


class TestCalcDamageVsSmogonSetsChampions:
    """Champions sets carry `sps`; the tool used to skip every one of them.
    Both directions must iterate the SP sets, label them, and honour
    attacker_stage (-1 = Intimidate)."""

    @pytest.fixture
    def champions_session(self):
        from vgc_mcp_core.rules.regulation_loader import get_regulation_config
        cfg = get_regulation_config()
        cfg.set_session_regulation("reg_mc_champs")
        try:
            yield cfg
        finally:
            cfg.clear_session_override()

    @staticmethod
    def _wave_crash():
        from vgc_mcp_core.models.move import Move, MoveCategory
        return Move(name="wave-crash", type="water", category=MoveCategory.PHYSICAL,
                    power=120, accuracy=100)

    @staticmethod
    def _setup(mock_pokeapi, mock_smogon, move):
        from vgc_mcp_core.models.pokemon import BaseStats
        delphox = {"base_stats": {"hp": 75, "attack": 69, "defense": 72,
                                  "special_attack": 114, "special_defense": 100, "speed": 104},
                   "types": ["fire", "psychic"]}
        basculegion = {"base_stats": {"hp": 120, "attack": 112, "defense": 65,
                                      "special_attack": 80, "special_defense": 75, "speed": 78},
                       "types": ["water", "ghost"]}
        data = {"delphox": delphox, "basculegion": basculegion}
        mock_pokeapi.get_pokemon = AsyncMock(side_effect=lambda n: data[n])
        mock_pokeapi.get_base_stats = AsyncMock(side_effect=lambda n: BaseStats(**data[n]["base_stats"]))
        mock_pokeapi.get_pokemon_types = AsyncMock(side_effect=lambda n: data[n]["types"])
        mock_pokeapi.get_pokemon_abilities = AsyncMock(return_value=["Blaze"])
        mock_pokeapi.get_move = AsyncMock(return_value=move)
        mock_smogon.get_pokemon_usage = AsyncMock(return_value={
            "spreads": [
                {"nature": "Adamant", "sps": {"hp": 24, "attack": 16, "defense": 0,
                                               "special_attack": 0, "special_defense": 0, "speed": 26},
                 "format_system": "champions", "usage": 31.0},
                {"nature": "Jolly", "sps": {"hp": 2, "attack": 32, "defense": 0,
                                             "special_attack": 0, "special_defense": 0, "speed": 32},
                 "format_system": "champions", "usage": 20.0},
            ],
            "items": {"Choice Band": 50.0},
            "abilities": {"Swift Swim": 70.0},
            "tera_types": {},
            "_meta": {"month": "2026-09", "format": "gen9championsvgc2026regmc", "rating": 1630},
        })

    async def test_from_direction_iterates_sp_sets_and_applies_intimidate(
        self, champions_session, tools, mock_pokeapi, mock_smogon
    ):
        self._setup(mock_pokeapi, mock_smogon, self._wave_crash())
        fn = tools["calc_damage_vs_smogon_sets"].fn
        common = dict(my_pokemon="delphox", my_nature="timid", my_hp_evs=4, my_spa_evs=32,
                      my_spe_evs=30, opponent_pokemon="basculegion", move="wave-crash",
                      direction="from")
        neutral = await fn(**common)
        assert neutral.get("success") is not False, neutral
        sets = neutral["damage_vs_sets"]
        assert len(sets) == 2
        assert sets[0]["sps"] == "24 HP / 16 Atk / 26 Spe"
        assert sets[0]["spread_line"] == "Adamant 24/16/0/0/0/26 SP @ choice-band"
        assert sets[0]["allocation_unit"] == "SP"
        assert neutral["your_build"]["sps"]["SpA"] == 32
        assert neutral["your_build"]["final_stats"]["special_attack"] == 166  # 114 base + 32 SP + 20, Timid is neutral on SpA
        assert neutral["meta_info"]["month"] == "2026-09"

        intimidated = await fn(**common, attacker_stage=-1)
        assert intimidated["attacker_stage"] == -1
        def _max_dmg(entry):  # "71-84 (45.2%-53.1%)" -> 84
            return int(entry["damage_range"].split("-")[1].split()[0])

        for n, i in zip(sets, intimidated["damage_vs_sets"]):
            assert _max_dmg(i) < _max_dmg(n)

    async def test_to_direction_uses_sp_sets(self, champions_session, tools, mock_pokeapi, mock_smogon):
        from vgc_mcp_core.models.move import Move, MoveCategory
        psychic = Move(name="psychic", type="psychic", category=MoveCategory.SPECIAL,
                       power=90, accuracy=100)
        self._setup(mock_pokeapi, mock_smogon, psychic)
        fn = tools["calc_damage_vs_smogon_sets"].fn
        res = await fn(my_pokemon="delphox", my_nature="timid", my_spa_evs=32, my_spe_evs=32,
                       opponent_pokemon="basculegion", move="psychic", direction="to")
        sets = res["damage_vs_sets"]
        assert len(sets) == 2
        # 24 HP SP set is bulkier than the 2 HP SP set -> different damage ranges
        assert sets[0]["damage_range"] != sets[1]["damage_range"]

    async def test_intimidate_auto_applied_when_my_side_has_it(
        self, champions_session, tools, mock_pokeapi, mock_smogon
    ):
        self._setup(mock_pokeapi, mock_smogon, self._wave_crash())
        fn = tools["calc_damage_vs_smogon_sets"].fn
        res = await fn(my_pokemon="delphox", my_nature="timid", my_hp_evs=4, my_spa_evs=32,
                       my_spe_evs=30, my_ability="intimidate",
                       opponent_pokemon="basculegion", move="wave-crash", direction="from")
        assert res["intimidate"]["applied"] is True
        assert res["intimidate"]["stage"] == -1
        assert res["intimidate"]["intimidate_user"] == "delphox"
        assert "survives" in res["intimidate"]["summary"]

        def _max_dmg(d):
            return int(d["damage_range"].split("-")[1].split()[0])

        for row in res["damage_vs_sets"]:
            assert row["after_intimidate"]["attack_stage"] == -1
            assert _max_dmg(row["after_intimidate"]) < _max_dmg(row)
            assert row["after_intimidate"]["outcome"]

    @pytest.mark.parametrize("item", ["White Herb", "Clear Amulet"])
    async def test_attacker_item_cancels_intimidate(
        self, champions_session, tools, mock_pokeapi, mock_smogon, item
    ):
        self._setup(mock_pokeapi, mock_smogon, self._wave_crash())
        usage = mock_smogon.get_pokemon_usage.return_value
        mock_smogon.get_pokemon_usage.return_value = {**usage, "items": {item: 60.0}}
        res = await tools["calc_damage_vs_smogon_sets"].fn(
            my_pokemon="delphox", my_nature="timid", my_hp_evs=4, my_ability="intimidate",
            opponent_pokemon="basculegion", move="wave-crash", direction="from")
        assert res["intimidate"]["applied"] is False and res["intimidate"]["stage"] == 0
        assert all("after_intimidate" not in row for row in res["damage_vs_sets"])

    async def test_intimidate_auto_from_pokemons_real_ability_not_pokeapi_first(
        self, champions_session, tools, mock_pokeapi, mock_smogon
    ):
        """No my_ability passed: Smogon says my Pokemon runs Intimidate, pokeapi
        lists Blaze first. The Intimidate row must appear automatically."""
        self._setup(mock_pokeapi, mock_smogon, self._wave_crash())
        opp_usage = mock_smogon.get_pokemon_usage.return_value
        my_usage = {**opp_usage, "abilities": {"Intimidate": 90.0}}
        mock_smogon.get_pokemon_usage = AsyncMock(
            side_effect=lambda n, *a, **k: my_usage if n == "delphox" else opp_usage)
        fn = tools["calc_damage_vs_smogon_sets"].fn
        res = await fn(my_pokemon="delphox", my_nature="timid",
                       opponent_pokemon="basculegion", move="wave-crash", direction="from")
        assert res["your_build"]["ability"] == "intimidate"
        assert res["intimidate"]["applied"] is True
        assert res["intimidate"]["source"].startswith("auto")
        assert all("after_intimidate" in r for r in res["damage_vs_sets"])

    async def test_intimidate_requested_without_defender_having_it(
        self, champions_session, tools, mock_pokeapi, mock_smogon
    ):
        """intimidate=True = partner Intimidate: applies even to a Blaze defender."""
        self._setup(mock_pokeapi, mock_smogon, self._wave_crash())
        fn = tools["calc_damage_vs_smogon_sets"].fn
        res = await fn(my_pokemon="delphox", my_nature="timid", my_ability="blaze",
                       opponent_pokemon="basculegion", move="wave-crash", direction="from",
                       intimidate=True)
        assert res["intimidate"]["applied"] is True
        assert res["intimidate"]["source"] == "requested"
        assert "partner" in res["intimidate"]["intimidate_user"]
        assert all(r["after_intimidate"]["attack_stage"] == -1 for r in res["damage_vs_sets"])

    async def test_intimidate_false_suppresses_even_when_defender_has_it(
        self, champions_session, tools, mock_pokeapi, mock_smogon
    ):
        self._setup(mock_pokeapi, mock_smogon, self._wave_crash())
        fn = tools["calc_damage_vs_smogon_sets"].fn
        res = await fn(my_pokemon="delphox", my_nature="timid", my_ability="intimidate",
                       opponent_pokemon="basculegion", move="wave-crash", direction="from",
                       intimidate=False)
        assert "intimidate" not in res
        assert all("after_intimidate" not in r for r in res["damage_vs_sets"])

    async def test_intimidate_blocked_by_clear_body(
        self, champions_session, tools, mock_pokeapi, mock_smogon
    ):
        self._setup(mock_pokeapi, mock_smogon, self._wave_crash())
        usage = mock_smogon.get_pokemon_usage.return_value
        usage["abilities"] = {"Clear Body": 80.0}
        fn = tools["calc_damage_vs_smogon_sets"].fn
        res = await fn(my_pokemon="delphox", my_nature="timid", my_ability="intimidate",
                       opponent_pokemon="basculegion", move="wave-crash", direction="from")
        assert res["intimidate"]["applied"] is False
        assert "blocked" in res["intimidate"]["note"].lower()
        assert all("after_intimidate" not in r for r in res["damage_vs_sets"])

    async def test_no_intimidate_on_special_move_or_without_ability(
        self, champions_session, tools, mock_pokeapi, mock_smogon
    ):
        from vgc_mcp_core.models.move import Move, MoveCategory
        self._setup(mock_pokeapi, mock_smogon, self._wave_crash())
        fn = tools["calc_damage_vs_smogon_sets"].fn
        # Blaze defender -> nothing to apply
        res = await fn(my_pokemon="delphox", my_nature="timid", my_ability="blaze",
                       opponent_pokemon="basculegion", move="wave-crash", direction="from")
        assert "intimidate" not in res
        # Intimidate defender but a special move -> no Atk drop
        mock_pokeapi.get_move = AsyncMock(return_value=Move(
            name="surf", type="water", category=MoveCategory.SPECIAL, power=90, accuracy=100))
        res = await fn(my_pokemon="delphox", my_nature="timid", my_ability="intimidate",
                       opponent_pokemon="basculegion", move="surf", direction="from")
        assert "intimidate" not in res
        assert all("after_intimidate" not in r for r in res["damage_vs_sets"])

    async def test_sp_budget_enforced(self, champions_session, tools, mock_pokeapi, mock_smogon):
        self._setup(mock_pokeapi, mock_smogon, self._wave_crash())
        fn = tools["calc_damage_vs_smogon_sets"].fn
        res = await fn(my_pokemon="delphox", my_nature="timid", my_spa_evs=252,
                       opponent_pokemon="basculegion", move="wave-crash")
        assert res["success"] is False


class TestAnalyzeSpeedMatchup:
    """Tests for analyze_speed_matchup."""

    async def test_faster_pokemon_is_identified(self, tools, mock_pokeapi):
        mock_pokeapi.get_pokemon = AsyncMock(
            side_effect=lambda name: FLUTTER_MANE if "flutter" in name else INCINEROAR)
        fn = tools["analyze_speed_matchup"].fn
        result = await fn(my_pokemon="flutter-mane", opponent_pokemon="incineroar")
        assert result.get("success", True) is not False
        # Base 135 vs 60, both jolly 252 — we must be flagged faster
        assert "faster" in str(result).lower()

    async def test_unknown_pokemon_is_error(self, tools, mock_pokeapi):
        mock_pokeapi.get_pokemon = AsyncMock(return_value=None)
        fn = tools["analyze_speed_matchup"].fn
        result = await fn(my_pokemon="ghost-mon", opponent_pokemon="incineroar")
        assert result["success"] is False


class TestCheckTeamVsThreat:
    async def test_empty_team_is_error(self, tools, mock_team_manager):
        mock_team_manager.size = 0
        fn = tools["check_team_vs_threat"].fn
        result = await fn(threat_pokemon="flutter-mane")
        assert result["success"] is False
        assert "team" in result["message"].lower()


class TestImportAndAnalyzeChampions:
    """import_and_analyze reads Champions pastes (SPs and SP-scale EVs) with alias stones."""

    @pytest.fixture
    def champions_tools(self):
        from vgc_mcp_core.models.pokemon import BaseStats
        from vgc_mcp_core.team.manager import TeamManager

        pokeapi = AsyncMock()
        pokeapi.get_base_stats.return_value = BaseStats(
            hp=108, attack=130, defense=95, special_attack=80, special_defense=85, speed=102,
        )
        pokeapi.get_pokemon_types.return_value = ["Dragon", "Ground"]
        team_manager = TeamManager()
        analyzer = MagicMock()
        analyzer.get_summary.return_value = {}
        mcp = FastMCP("test")
        register_workflow_tools(mcp, pokeapi, AsyncMock(), team_manager, analyzer)
        fn = {t.name: t for t in mcp._tool_manager._tools.values()}["import_and_analyze"].fn
        return fn, team_manager

    @pytest.mark.parametrize("spread_line", [
        "SPs: 2 HP / 32 Atk / 32 Spe",
        "EVs: 2 HP / 32 Atk / 32 Spe",  # official Showdown Champions paste
    ])
    async def test_sp_spread_with_alias_stone(self, champions_tools, spread_line, live_champions_code):
        fn, team_manager = champions_tools
        paste = f"Garchomp @ GarchompiteZ\n{spread_line}\nJolly Nature\n- Earthquake"
        result = await fn(paste=paste)

        assert result["success"] is True, result
        assert result["import_errors"] == []
        assert result["team"][0]["name"] == "Garchomp"
        build = team_manager.team.slots[0].pokemon
        assert build.format_system == "champions"
        assert (build.sps.hp, build.sps.attack, build.sps.speed) == (2, 32, 32)
        assert build.evs.attack == 0
        # floor((102 + 32 + 20) * 1.1) = 169
        assert result["speed_structure"][0]["speed"] == 169
        assert result["legality"]["regulation"] == live_champions_code

    async def test_mainline_evs_stay_evs(self, champions_tools):
        fn, team_manager = champions_tools
        paste = "Garchomp @ Life Orb\nEVs: 4 HP / 252 Atk / 252 Spe\nJolly Nature\n- Earthquake"
        result = await fn(paste=paste)

        assert result["success"] is True, result
        build = team_manager.team.slots[0].pokemon
        assert build.format_system == "mainline"
        assert build.evs.attack == 252


GARCHOMP_SP_PASTE = "Garchomp @ GarchompiteZ\nSPs: 2 HP / 32 Atk / 32 Spe\nJolly Nature\n- Earthquake"


def _garchomp_tools(get_base_stats_side_effect=None):
    """Registered workflow tools over a real TeamManager and a mocked PokeAPI."""
    from vgc_mcp_core.models.pokemon import BaseStats
    from vgc_mcp_core.team.manager import TeamManager

    pokeapi = AsyncMock()
    pokeapi.get_base_stats.return_value = BaseStats(
        hp=108, attack=130, defense=95, special_attack=80, special_defense=85, speed=102,
    )
    if get_base_stats_side_effect is not None:
        pokeapi.get_base_stats.side_effect = get_base_stats_side_effect
    pokeapi.get_pokemon_types.return_value = ["Dragon", "Ground"]
    team_manager = TeamManager()
    analyzer = MagicMock()
    analyzer.get_summary.return_value = {}
    mcp = FastMCP("test")
    register_workflow_tools(mcp, pokeapi, AsyncMock(), team_manager, analyzer)
    return {t.name: t.fn for t in mcp._tool_manager._tools.values()}, team_manager


def _existing_build():
    from vgc_mcp_core.models.pokemon import BaseStats, EVSpread, Nature, PokemonBuild

    return PokemonBuild(
        name="incineroar",
        base_stats=BaseStats(hp=95, attack=115, defense=90,
                             special_attack=80, special_defense=90, speed=60),
        nature=Nature.CAREFUL, evs=EVSpread(), types=["Fire", "Dark"],
    )


def _incineroar_unavailable(name):
    """get_base_stats side effect: Garchomp builds, Incineroar's lookup fails."""
    from vgc_mcp_core.models.pokemon import BaseStats

    if name == "incineroar":
        raise RuntimeError("API unavailable")
    return BaseStats(hp=108, attack=130, defense=95,
                     special_attack=80, special_defense=85, speed=102)


TWO_MEMBER_PASTE = (
    GARCHOMP_SP_PASTE
    + "\n\nIncineroar @ Sitrus Berry\nSPs: 32 HP\nCareful Nature\n- Fake Out"
)


class TestImportFailures:
    """A failed build is a failed import: never a success, never a cleared team."""

    async def test_no_builds_is_failure_and_keeps_team(self):
        fns, team_manager = _garchomp_tools(RuntimeError("API unavailable"))
        team_manager.add_pokemon(_existing_build())

        result = await fns["import_and_analyze"](paste=GARCHOMP_SP_PASTE)

        assert result["success"] is False
        assert "API unavailable" in result["import_errors"][0]
        assert team_manager.size == 1
        assert team_manager.team.slots[0].pokemon.name == "incineroar"

    async def test_partial_failure_is_failure_and_keeps_team(self):
        fns, team_manager = _garchomp_tools(_incineroar_unavailable)
        team_manager.add_pokemon(_existing_build())

        result = await fns["import_and_analyze"](paste=TWO_MEMBER_PASTE)

        assert result["success"] is False, result
        assert result["error"] == "api_error"
        assert any("Incineroar: API unavailable" in e for e in result["import_errors"])
        assert "not changed" in result["message"]
        # The seeded team is untouched: not cleared, not replaced by Garchomp.
        assert team_manager.size == 1
        assert team_manager.team.slots[0].pokemon.name == "incineroar"

    async def test_partial_failure_without_load_is_failure(self):
        fns, team_manager = _garchomp_tools(_incineroar_unavailable)
        result = await fns["import_and_analyze"](paste=TWO_MEMBER_PASTE, load_to_team=False)
        assert result["success"] is False
        assert team_manager.size == 0

    async def test_rejected_add_is_failure_and_keeps_team(self):
        fns, team_manager = _garchomp_tools()
        team_manager.add_pokemon(_existing_build())
        paste = GARCHOMP_SP_PASTE + "\n\n" + GARCHOMP_SP_PASTE.replace("GarchompiteZ", "Life Orb")
        result = await fns["import_and_analyze"](paste=paste)

        assert result["success"] is False, result
        assert result["error"] == "species_clause_violation"
        assert team_manager.size == 1
        assert team_manager.team.slots[0].pokemon.name == "incineroar"

    async def test_full_import_replaces_team(self):
        fns, team_manager = _garchomp_tools()
        team_manager.add_pokemon(_existing_build())
        result = await fns["import_and_analyze"](paste=TWO_MEMBER_PASTE)

        assert result["success"] is True, result
        assert result["team_size"] == 2 == team_manager.size
        assert result["import_errors"] == []


class TestPasteChecks:
    """full_team_check and fix_team_issues build pastes through the import path."""

    async def test_full_team_check_champions_paste(self, live_champions_code):
        fns, team_manager = _garchomp_tools()
        result = await fns["full_team_check"](paste=GARCHOMP_SP_PASTE)

        assert result["pokemon"] == ["garchomp-mega-z"]
        assert result["legality"]["valid"] is True, result
        assert result["legality"]["regulation"] == live_champions_code
        assert team_manager.size == 0  # a paste check never loads the team

    async def test_full_team_check_flags_illegal_stone(self):
        from vgc_mcp_core.rules.regulation_loader import get_regulation_config

        fns, _ = _garchomp_tools()
        get_regulation_config().set_session_regulation("reg_mb_champs")
        result = await fns["full_team_check"](paste=GARCHOMP_SP_PASTE)

        assert result["legality"]["valid"] is False
        assert any("Mega Stone" in i for i in result["legality"]["issues"])

    async def test_full_team_check_loaded_team(self):
        fns, team_manager = _garchomp_tools()
        team_manager.add_pokemon(_existing_build())
        result = await fns["full_team_check"]()
        assert result["pokemon"] == ["incineroar"]
        assert "legality" in result

    async def test_full_team_check_partial_failure_is_not_legal(self):
        fns, team_manager = _garchomp_tools(_incineroar_unavailable)
        result = await fns["full_team_check"](paste=TWO_MEMBER_PASTE)

        assert any("Incineroar: API unavailable" in e for e in result["import_errors"])
        assert result["legality"]["valid"] is False, result
        assert "None - team is legal" not in result["legality"]["issues"]
        assert any("unconfirmed" in i for i in result["legality"]["issues"])
        assert result["tournament_ready"] is False
        assert "Team is tournament legal" not in result["strengths"]
        assert team_manager.size == 0

    async def test_full_team_check_build_failure(self):
        fns, _ = _garchomp_tools(RuntimeError("API unavailable"))
        result = await fns["full_team_check"](paste=GARCHOMP_SP_PASTE)
        assert result["success"] is False

    async def test_fix_team_issues_paste(self, live_champions_code):
        fns, team_manager = _garchomp_tools()
        result = await fns["fix_team_issues"](paste=GARCHOMP_SP_PASTE)

        assert result["team_size"] == 1
        assert result["regulation"] == live_champions_code
        assert "incomplete_team" in result["priority_order"]
        assert team_manager.size == 0

    async def test_fix_team_issues_loaded_team(self):
        fns, team_manager = _garchomp_tools()
        team_manager.add_pokemon(_existing_build())
        result = await fns["fix_team_issues"]()
        assert result["team_size"] == 1

    async def test_fix_team_issues_build_failure(self):
        fns, _ = _garchomp_tools(RuntimeError("API unavailable"))
        result = await fns["fix_team_issues"](paste=GARCHOMP_SP_PASTE)
        assert result["success"] is False


def _mega_issue(result):
    return next((i for i in result.get("issues", []) if i["type"] == "illegal_mega_stone"), None)


TWO_STONE_PASTE = GARCHOMP_SP_PASTE + "\n\nGengar @ Gengarite\nSPs: 32 SpA\nTimid Nature\n- Shadow Ball"


class TestFixTeamIssuesMegaStones:
    """fix_team_issues reports Mega Stones the regulation does not allow."""

    async def test_illegal_stone_in_active_reg_flagged(self):
        from vgc_mcp_core.rules.regulation_loader import get_regulation_config

        fns, _ = _garchomp_tools()
        get_regulation_config().set_session_regulation("reg_mb_champs")  # pre-Garchompite Z
        result = await fns["fix_team_issues"](paste=GARCHOMP_SP_PASTE)

        issue = _mega_issue(result)
        assert issue is not None, result
        assert issue["severity"] == "critical"
        assert "garchomp" in issue["description"]
        fix = next(f for f in result["fixes"] if f["for_issue"] == "illegal_mega_stone")
        assert "reg_mb_champs" in fix["action"]
        assert result["priority_order"][0] == "illegal_mega_stone"

    async def test_legal_stone_not_flagged(self):
        from vgc_mcp_core.rules.regulation_loader import get_regulation_config

        fns, _ = _garchomp_tools()
        get_regulation_config().set_session_regulation("reg_mc_champs")
        result = await fns["fix_team_issues"](paste=GARCHOMP_SP_PASTE)

        assert _mega_issue(result) is None, result
        assert result["regulation"] == "reg_mc_champs"

    async def test_paste_auto_detect_sets_checked_regulation(self, live_champions_code):
        """An inferred mainline session that receives a Champions paste is checked against the new reg."""
        from vgc_mcp_core.rules.regulation_loader import get_regulation_config

        fns, _ = _garchomp_tools()
        get_regulation_config().set_session_regulation("reg_f", by_user=False)
        result = await fns["fix_team_issues"](paste=GARCHOMP_SP_PASTE)

        assert get_regulation_config().current_regulation == live_champions_code
        assert result["regulation"] == live_champions_code
        assert _mega_issue(result) is None, result

    async def test_explicit_regulation_respected(self):
        from vgc_mcp_core.rules.regulation_loader import get_regulation_config

        fns, _ = _garchomp_tools()
        get_regulation_config().set_session_regulation("reg_mc_champs")
        result = await fns["fix_team_issues"](paste=GARCHOMP_SP_PASTE, regulation="Reg MB")

        assert result["regulation"] == "reg_mb_champs"
        assert _mega_issue(result) is not None, result
        assert get_regulation_config().current_regulation == "reg_mc_champs"  # session untouched

    async def test_mainline_regulation_allows_no_stones(self):
        fns, _ = _garchomp_tools()
        result = await fns["fix_team_issues"](paste=TWO_STONE_PASTE, regulation="reg_f")

        issue = _mega_issue(result)
        assert issue is not None, result
        assert "garchomp" in issue["description"] and "gengar" in issue["description"]

    async def test_unknown_regulation_is_structured_error(self):
        fns, _ = _garchomp_tools()
        result = await fns["fix_team_issues"](paste=GARCHOMP_SP_PASTE, regulation="reg_zz_nope")
        assert result["success"] is False
        assert result["error"] == "invalid_parameter"

    async def test_two_stones_match_validate_team_rules(self):
        """Holding two different legal stones is not a rule violation (one Mega per battle is a battle rule)."""
        from vgc_mcp_core.rules.regulation_loader import get_regulation_config
        from vgc_mcp_core.rules.vgc_rules import validate_team_rules

        fns, team_manager = _garchomp_tools()
        get_regulation_config().set_session_regulation("reg_mc_champs")
        await fns["import_and_analyze"](paste=TWO_STONE_PASTE)
        assert team_manager.size == 2

        rules = validate_team_rules(team_manager.team, "reg_mc_champs")
        result = await fns["fix_team_issues"]()

        assert rules["illegal_mega_stones"] == []
        assert not any("Mega Stone" in v for v in rules["violations"])
        assert _mega_issue(result) is None, result

    async def test_loaded_team_illegal_stone_flagged(self):
        fns, team_manager = _garchomp_tools()
        await fns["import_and_analyze"](paste=GARCHOMP_SP_PASTE)
        result = await fns["fix_team_issues"](regulation="reg_mb_champs")
        assert _mega_issue(result) is not None, result
