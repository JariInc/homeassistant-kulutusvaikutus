# Plotly-kuvaajat

Kolme valmista kuvaajaa: reaaliaikainen hintakuvaaja, kulutusvaikutuksen päivät ja kuukausikustannukset. Kaikki käyttävät [Plotly Graph Card](https://github.com/dbuezas/lovelace-plotly-graph-card) -korttia; asenna se Home Assistant Marketplacesta (haku: *Plotly Graph Card*) tai kortin oman ohjeen mukaan.

## Reaaliaikainen kuvaaja (7 vrk)

Pörssihinta (katkoviiva), kulutuspainotettu keskihinta (viiva) ja kulutusvaikutus (alue). Kaikki kolme ovat yksikössä €/kWh (tai `c/kWh`, jos hinnan yksikkö on vaihdettu asetuksista), joten ne mahtuvat samalle akselille.

```yaml
type: custom:plotly-graph
hours_to_show: 7d
refresh_interval: 30
entities:
  - entity: binary_sensor.kulutusvaikutus_cheap_electricity
    attribute: current_price
    name: Pörssihinta
    unit_of_measurement: "€/kWh"
    line:
      color: "#4c8eda"
      dash: dash
      width: 1.5
  - entity: sensor.kulutusvaikutus_weighted_average_price_current_month
    name: Painotettu keskihinta (kuukausi)
    unit_of_measurement: "€/kWh"
    line:
      color: "#e8a33d"
      width: 2
  - entity: sensor.kulutusvaikutus_consumption_effect_current_month
    name: Kulutusvaikutus (kuukausi)
    unit_of_measurement: "€/kWh"
    fill: tozeroy
    fillcolor: "rgba(46, 160, 67, 0.25)"
    line:
      color: "#2ea043"
      width: 2
layout:
  height: 400
  yaxis:
    title:
      text: €/kWh
    zeroline: true
  legend:
    orientation: h
  hovermode: x unified
config:
  scrollZoom: false
```

### Mistä sarjat tulevat

| Sarja | Lähde | Huom |
|---|---|---|
| Pörssihinta | `binary_sensor.kulutusvaikutus_cheap_electricity` -anturin `current_price`-attribuutti | Sama hinta, jota integraatio käyttää laskennassa, joten se toimii myös `sahkotin.fi`-lähteellä. Jos sinulla on oma pörssihintasensori, korvaa tämä trace sillä: `- entity: sensor.oma_hinta`. |
| Painotettu keskihinta | `sensor.kulutusvaikutus_weighted_average_price_current_month` | Kuukauden kulutuspainotettu keskihinta, joka päivittyy koko ajan. |
| Kulutusvaikutus | `sensor.kulutusvaikutus_consumption_effect_current_month` | `fill: tozeroy` näyttää alijäämän nollaviivan alapuolella (säästö) ja ylijäämän yläpuolella (lisäkulu). |

Kaikki kolme sarjaa ilmoittavat saman `unit_of_measurement`-arvon, jotta kortti piirtää ne samalle akselille. Jos hinnan yksikkö on asetuksissa `c/kWh`, vaihda myös nämä arvot.

## Kulutusvaikutuksen päivät (kuluva kuukausi)

Pylväät näyttävät kuukauden päivien kulutusvaikutuksen ja viiva kuluvan kuukauden kulutusvaikutuksen. Akseli alkaa kuun 1. päivästä ja päättyy nykyhetkeen.

- `hours_to_show: current_month` valitsee dataksi kuluvan kalenterikuukauden: edellisen kuukauden luvut eivät mahdu mukaan. Kortin oma `current_month` ulottuu kuitenkin kuun loppuun asti, joten tulevat päivät veisivät akselilta tilaa.
- `layout.xaxis.range` rajaa näkyvän akselin kuun alusta nykyhetkeen. Se lasketaan `$ex`-lausekkeella, joten raja siirtyy eteenpäin kortin päivittyessä eikä kuukauden vaihtuessa tarvitse koskea kuvaajaan. `$ex` kirjoitetaan `range`-avaimen arvoksi (`range: $ex ...`), ei sen alaiseksi avaimeksi – muuten kortti jättää lausekkeen arvioimatta ja piirtää koko kuukauden.

```yaml
type: custom:plotly-graph
hours_to_show: current_month
refresh_interval: 600
entities:
  # Päivän kulutusvaikutus: päiväanturin päiväkohtaiset pitkän aikavälin tilastot.
  - entity: sensor.kulutusvaikutus_consumption_effect_current_day
    name: Kulutusvaikutus (päivä)
    statistic: mean
    period: day
    type: bar
    unit_of_measurement: "€/kWh"
    marker:
      color: "rgba(163, 113, 247, 0.35)"
  # Kuukauden kulutusvaikutus: kuukausianturin tallennettu historia.
  - entity: sensor.kulutusvaikutus_consumption_effect_current_month
    name: Kulutusvaikutus (kuukausi)
    unit_of_measurement: "€/kWh"
    line:
      color: "#2ea043"
      width: 2
layout:
  height: 400
  xaxis:
    # Kuun 1. päivästä nykyhetkeen; pylväät ja viiva piirtyvät vain tälle välille.
    range: >-
      $ex [new Date(new Date().getFullYear(), new Date().getMonth(), 1), new Date()]
  yaxis:
    title:
      text: €/kWh
    zeroline: true
  legend:
    orientation: h
  hovermode: x unified
config:
  scrollZoom: false
```

### Mistä sarjat tulevat

| Sarja | Lähde | Huom |
|---|---|---|
| Kulutusvaikutus (päivä) | `sensor.kulutusvaikutus_consumption_effect_current_day` -anturin pitkän aikavälin tilastot (`statistic: mean`, `period: day`) | Pylväs on päivän *keskiarvo* päiväanturin juoksevasta arvosta, ei päivän viimeinen luku. Tilastot säilyvät `recorder`in siivouksesta riippumatta. |
| Kulutusvaikutus (kuukausi) | `sensor.kulutusvaikutus_consumption_effect_current_month` | Kuvaajan viiva on anturin tallennettu historia, joten se kertoo miten kuukauden arvo on kehittynyt. |

- Molemmat sarjat ovat samassa yksikössä kuin anturit (`€/kWh` tai `c/kWh`), joten ne mahtuvat samalle akselille. Jos yksikkö on `c/kWh`, vaihda `unit_of_measurement` ja akselin otsikko.
- Kuluvan päivän pylväs on kesken päivää osittainen: se on päivän tähänastinen keskiarvo ja tarkentuu päivän edetessä. Aiempien päivien pylväät ovat lopullisia.
- Kuukausiviiva tulee `recorder`ista, jonka oletussäilytys on 10 päivää: oletusasetuksilla viiva alkaa noin 10 päivän takaa, vaikka pylväät näkyvät koko kuukaudelta. Pidempi historia vaatii `recorder`-asetusten muuttamista (esim. `purge_keep_days`).
- Kuukausiviiva nollautuu kuun 1. päivänä, joten kuun vaihteessa sekä pylväät että viiva alkavat alusta.

## Kuukausikustannukset (12 kk)

Pylväät näyttävät jokaisen päättyneen kuukauden kustannukset euroina: mitä kulutus maksoi pörssisähköllä ja mitä se maksoi omalla kulutusvaikutteisella sopimuksella (perushinta + kulutusvaikutus). Luvut tulevat kuluvaa kuukautta kuvaavien antureiden `monthly`-attribuutista, jossa on enintään 12 päättynyttä kuukautta riveinä `{month, kwh, effect, weighted_average, simple_average}`.

```yaml
type: custom:plotly-graph
grid_options:
  columns: 48
  rows: auto
hours_to_show: 380d
refresh_interval: 600
entities:
  # Pörssisähkö: kuukauden kWh × kuukauden painotettu keskihinta.
  - entity: ""
    name: Pörssisähkö
    type: bar
    unit_of_measurement: "€"
    marker:
      color: "#4c8eda"
    x: >-
      $ex hass.states['sensor.kulutusvaikutus_weighted_average_price_current_month'].attributes.monthly.map(m => new Date(m.month + '-01T12:00:00'))
    y: >-
      $ex hass.states['sensor.kulutusvaikutus_weighted_average_price_current_month'].attributes.monthly.map(m => m.weighted_average == null ? null : 0.01 * m.kwh * m.weighted_average)
  # Oma sopimus: kuukauden kWh × (perushinta + kulutusvaikutus).
  - entity: ""
    name: Efektiivinen hinta
    type: bar
    unit_of_measurement: "€"
    marker:
      color: "#e8a33d"
    x: >-
      $ex hass.states['sensor.kulutusvaikutus_weighted_average_price_current_month'].attributes.monthly.map(m => new Date(m.month + '-01T12:00:00'))
    y: >-
      $ex hass.states['sensor.kulutusvaikutus_weighted_average_price_current_month'].attributes.monthly.map(m => m.effect == null ? null : 0.01 * m.kwh * (5.24 + m.effect))
layout:
  height: 400
  barmode: group
  yaxis:
    title:
      text: €
  legend:
    orientation: h
  hovermode: x unified
config:
  scrollZoom: false
```

### Miten kuvaaja laskee

- `x` ja `y` tulevat suoraan `monthly`-attribuutista – kuvaaja ei tarvitse tilastoja eikä `fn`-suodattimia. Attribuutti on molemmilla kuluvan kuukauden antureilla, joten voit käyttää kummankin nimeä.
- **Pörssisähkö** = `kwh × weighted_average`, **efektiivinen hinta** = `kwh × (perushinta + effect)`. Kertoimet `0.01` muuttavat sentit euroiksi; jos hinnan yksikkö on `€/kWh`, käytä kerrointa `1`.
- **Perushinta** on `y`-lausekkeessa (`5.24`); kirjoita se samassa yksikössä kuin anturit, siis sentteinä `5.24` tai euroina `0.0524`.
- Kuluva kuukausi ei ole mukana: se on kesken, ja sen luvut näkyvät kuukausiantureilta.

### Jos pylväät eivät näy

1. Tarkista attribuutti: *Kehittäjätyökalut → Tila* → `sensor.kulutusvaikutus_weighted_average_price_current_month` → `monthly`. Tyhjä lista tarkoittaa, ettei yhtään kuukautta ole vielä päättynyt integraation käyttöönoton jälkeen – ensimmäinen pylväs ilmestyy kuun vaihtuessa. Jos integraatio on ollut käynnissä yli kuukauden, kyse on asetuksesta.
2. Selaimen konsoli (**F12**) kertoo, jos `$ex`-lausekkeessa on kirjoitusvirhe tai anturin nimi on väärä (`undefined.attributes`).
3. Tarkista anturin nimi omasta Home Assistantista: entiteettitunnukset ovat englanniksi kaikilla kieliasetuksilla (esim. `sensor.kulutusvaikutus_weighted_average_price_current_month`), mutta näyttönimi on kieliasetuksen mukainen.

## Yleiset huomiot

- Kuukausianturit ovat juoksevia arvoja ja nollautuvat kuun 1. päivänä, joten kuukauden rajan yli ulottuva kuvaaja näyttää hypyn. Lyhyempi `hours_to_show` (esim. `48h`) tekee muutoksista luettavampia.
- Attribuutin historia tulee Home Assistantin `recorder`-tietokannasta, jonka oletusarvoinen säilytysaika on 10 päivää – `hours_to_show: 7d` mahtuu siihen. Jos anturi on rajattu tallennuksen ulkopuolelle, katkoviiva jää tyhjäksi – käytä silloin omaa hintasensoria.
- Hinnan yksikön vaihto (`€/kWh` ↔ `c/kWh`) kertoo kaikki kolme sarjaa sadalla; päivitä myös akselin otsikko.
- `refresh_interval` on sekunteina. Integraatio päivittää anturit valitun päivityksen liipaisimen mukaan, joten kovin tiheä päivitys ei tuo uutta tietoa.
- Älä kirjoita sarjan `yaxis`-arvoksi paljasta `y`-kirjainta: YAML voi tulkita sen booleaniksi ja kortti kaatuu virheeseen `yaxis.slice is not a function`. Käytä tarvittaessa lainausmerkkejä (`yaxis: "y"`); näissä esimerkeissä akselit muodostuvat yksiköistä, joten avainta ei tarvita.
