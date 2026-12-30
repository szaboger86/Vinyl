# NAS: DTS fül tartalom szerint – javaslat

*Mentve: 2026-12-27. Állapot: félretéve, később foglalkozunk vele.*

## A mostani működés

A NAS fül alfülei **mappanév szerint** működnek (`library/nas.py` → `DEFAULT_TABS`):

| Alfül | Mappa a zenemappán belül |
|---|---|
| Zene | a zenemappa, a többi fül mappái nélkül |
| DTS 6 ch | `DTS 6 ch (MKA)` |
| Mesejátékok | `Mesejátékok` |

A zenemappa jelenleg `smb://d-linkshare.local/Volume_1/Multimédia1/Audió`.

**Hátrány:** ha a NAS-on átnevezzük vagy szétszórjuk ezeket a mappákat, az alfül üres lesz. Ilyenkor
a fájlok a Zene fülön, a saját helyükön jelennek meg. A tallózó most már figyelmeztet, ha a
kiválasztott zenemappában nincsenek meg az alfülek mappái (`missing_tab_folders`), de ez csak a
rossz mappaválasztás ellen véd, az átrendezés ellen nem.

## Javaslat: a DTS fül tartalom szerint

- A program a háttérben bejárja a zenemappát, és összegyűjti azokat a **mappákat, amelyekben DTS
  hangsávos MKA** van. A sávokat az `ffprobe` ismeri fel; egy MKA kb. 0,35 s a hálózaton, a mostani
  55 fájlnál ez gyors.
- Az eredményt eltárolja (pl. kis SQLite-tábla vagy a beállítások mellett egy JSON), így csak az első
  bejárás tart tovább. Ez a hálózaton becslés szerint 10–30 s. Később csak a változásokat nézi
  (mappák módosítási ideje alapján).
- A DTS fül fája ezekből a mappákból épül, a valódi helyüktől függetlenül. Tooltipben vagy alcímben
  látszik, hol vannak a NAS-on.
- A bejárás a NAS fül első megnyitásakor vagy kézzel indulna („Frissítés” gomb). Közben a fül a
  legutóbb eltárolt eredményt mutatja.

## Ami tartalom szerint nem megy

- **Mesejátékok:** nincs megbízható tartalmi jel, ezért ennél marad a mappanév. Másik lehetőség, hogy
  a Beállítások → Zenetár → NAS fülön bármelyik mappához lehessen alfület rendelni (felirat · mappa
  táblázat; ez korábban is felmerült).

## Nyitott kérdések

- A DTS fülön csak a DTS-es MKA-k legyenek, vagy minden többcsatornás fájl (DTS-HD, AC3, TrueHD…)?
- Látsszanak-e ezek a fájlok a Zene fülön is, vagy csak a DTS fülön?
- Hol tároljuk az eredményt (a helyi zenetár adatbázisa mellett, vagy külön)?
