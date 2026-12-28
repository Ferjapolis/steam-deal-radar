from deal_radar.dlc import annotate_games, build_dlc_map, candidates, match_dlc

NORTHGARD = 466560
DETAILS = {
    NORTHGARD: {"name": "Northgard: Definitive Edition", "type": "game", "dlc": [11, 12, 13]},
    11: {"name": "Northgard – Gardariki, Clan del Hipogrifo", "type": "dlc", "dlc": [], "fullgame": {"appid": NORTHGARD, "name": "Northgard"}},
}
NAMES = {11: "Northgard - Gardariki, Clan of the Hippogriff", 12: "Northgard - Svardilfari, Clan of the Horse", 13: "Northgard - Sváfnir"}


def member(paid, day="2025-06-12", refunded=False, gift_from=None):
    return {"paid": paid, "currency": "USD", "day": day, "refunded": refunded, "gift_from": gift_from}


def row(title, appid=None, **members):
    return {"title": title, "appid": appid, "members": members}


def test_dlc_map_comes_from_base_lists_and_dlc_cards():
    dlc = build_dlc_map(DETAILS, NAMES)
    assert dlc[12] == (NORTHGARD, "Northgard - Svardilfari, Clan of the Horse")
    assert dlc[11][0] == NORTHGARD
    assert dlc[13] == (NORTHGARD, "Northgard - Sváfnir")  # los acentos no estorban


def test_match_accepts_exact_or_cut_at_a_separator_but_not_more_letters():
    pool = candidates(build_dlc_map(DETAILS, NAMES), {NORTHGARD: "Northgard: Definitive Edition"})
    assert match_dlc("Northgard - Gardariki", pool).appid == 11  # el historial omite el subtítulo
    assert match_dlc("Northgard - Svardilfari, Clan of the Horse", pool).appid == 12
    assert match_dlc("Northgard - Svafnir", pool).appid == 13
    assert match_dlc("Northgard", pool) is None  # el juego base no es un DLC
    assert match_dlc("North", pool) is None  # corta en medio de una palabra


def test_match_gives_up_on_a_tie():
    pool = candidates({1: (9, "Saga - Pack A, Edition 1"), 2: (9, "Saga - Pack A, Edition 2")})
    assert match_dlc("Saga - Pack A", pool) is None


def test_annotate_groups_dlc_under_the_base_row_and_summarizes_by_member():
    games = [
        row("Northgard: Definitive", None, Niko=member(70.5, "2022-03-31")),
        row("Northgard - Gardariki", None, Niko=member(2.69, "2025-06-10")),
        row("Northgard - Svardilfari, Clan of the Horse", None, Fer=member(1.49)),
        row("Northgard - Sváfnir", None, Niko=member(None, refunded=True)),
        row("Otro juego", 7, Fer=member(10.0)),
    ]
    summary = annotate_games(games, build_dlc_map(DETAILS, NAMES), {NORTHGARD: "Northgard: Definitive Edition"})
    base, gardariki, svard, svafnir, other = games
    assert "dlc_of" not in base and "dlc_of" not in other
    assert gardariki["appid"] == 11 and gardariki["dlc_of"] == {"appid": NORTHGARD, "title": "Northgard: Definitive Edition", "row": "Northgard: Definitive"}
    assert svard["dlc_of"]["row"] == "Northgard: Definitive"  # el título del historial es más corto que el de la tienda
    assert summary[NORTHGARD]["total"] == 3
    owned = {d["title"]: d["members"] for d in summary[NORTHGARD]["owned"]}
    assert owned["Northgard - Svardilfari, Clan of the Horse"]["Fer"]["paid"] == 1.49
    assert owned["Northgard - Sváfnir"]["Niko"]["refunded"] is True


def test_annotate_leaves_dlc_without_base_row_standalone():
    games = [row("Northgard - Gardariki", None, Niko=member(2.69))]
    annotate_games(games, build_dlc_map(DETAILS, NAMES), {NORTHGARD: "Northgard: Definitive Edition"})
    assert games[0]["dlc_of"]["row"] is None and games[0]["dlc_of"]["title"] == "Northgard: Definitive Edition"


def test_dlc_missing_from_the_base_list_is_inferred_from_the_owned_base():
    """Svardilfari no figura en la lista de DLC de la ficha, pero «Northgard - …» es de la única Northgard que tenemos."""
    games = [
        row("Northgard: Definitive", None, Niko=member(70.5)),
        row("Northgard - Svardilfari, Clan of the Horse", None, Fer=member(1.49)),
    ]
    summary = annotate_games(games, {}, {NORTHGARD: "Northgard: Definitive Edition", 99: "Northgard Battlegrounds"}, {NORTHGARD})
    assert games[1]["dlc_of"] == {"appid": NORTHGARD, "title": "Northgard: Definitive Edition", "row": "Northgard: Definitive"}
    assert games[1]["appid"] is None and "dlc_of" not in games[0]
    assert summary[NORTHGARD]["total"] == 1 and summary[NORTHGARD]["owned"][0]["title"].startswith("Northgard - Svard")


def test_inference_skips_rows_that_are_library_games_and_ambiguous_bases():
    played = member(10.0)
    played["hours"] = 5.0
    games = [row("Saga - Special", None, Fer=played)]
    annotate_games(games, {}, {1: "Saga: Special Edition"}, {1})
    assert "dlc_of" not in games[0]  # con horas es un juego de la biblioteca
    games = [row("Saga - Pack", None, Fer=member(2.0))]
    annotate_games(games, {}, {1: "Saga: One", 2: "Saga Two"}, {1, 2})
    assert "dlc_of" not in games[0]  # dos bases posibles: no se elige


def test_inference_ignores_editions_of_the_base_game():
    games = [row("Saga - Deluxe Edition", None, Fer=member(30.0)), row("Saga - The Final Cut", None, Fer=member(30.0))]
    annotate_games(games, {}, {1: "Saga"}, {1})
    assert all("dlc_of" not in g for g in games)
