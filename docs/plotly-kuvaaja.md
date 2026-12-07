# Plotly-kuvaaja

Yksi kuvaaja, jossa näkyvät pörssihinta (katkoviiva), kulutuspainotettu keskihinta (viiva) ja kulutusvaikutus (alue). Kaikki kolme ovat yksikössä €/kWh (tai `c/kWh`, jos hinnan yksikkö on vaihdettu asetuksista), joten ne mahtuvat samalle akselille.

Kuvaaja käyttää [Plotly Graph Card](https://github.com/dbuezas/lovelace-plotly-graph-card) -korttia. Asenna se HACSin kautta (haku: *Plotly Graph Card*) tai kortin oman ohjeen mukaan.

```yaml
type: custom:plotly-graph
hours_to_show: 7d
refresh_interval: 30
entities:
  - entity: binary_sensor.kulutusvaikutus_cheap_electricity
    attribute: current_price
    name: Pörssihinta
    line:
      color: "#4c8eda"
      dash: dash
      width: 1.5
  - entity: sensor.kulutusvaikutus_weighted_average_price_current_month
    name: Painotettu keskihinta (kuukausi)
    line:
      color: "#e8a33d"
      width: 2
  - entity: sensor.kulutusvaikutus_consumption_effect_current_month
    name: Kulutusvaikutus (kuukausi)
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

## Mistä sarjat tulevat

| Sarja | Lähde | Huom |
|---|---|---|
| Pörssihinta | `binary_sensor.kulutusvaikutus_cheap_electricity` -anturin `current_price`-attribuutti | Sama hinta, jota integraatio käyttää laskennassa, joten se toimii myös `sahkotin.fi`-lähteellä. Jos sinulla on oma pörssihintasensori, korvaa tämä trace sillä: `- entity: sensor.oma_hinta`. |
| Painotettu keskihinta | `sensor.kulutusvaikutus_weighted_average_price_current_month` | Kuukauden kulutuspainotettu keskihinta, joka päivittyy koko ajan. |
| Kulutusvaikutus | `sensor.kulutusvaikutus_consumption_effect_current_month` | `fill: tozeroy` näyttää alijäämän nollaviivan alapuolella (säästö) ja ylijäämän yläpuolella (lisäkulu). |

## Huomiot

- Kuukausianturit ovat juoksevia arvoja ja nollautuvat kuun 1. päivänä, joten kuukauden rajan yli ulottuva kuvaaja näyttää hypyn. Lyhyempi `hours_to_show` (esim. `48h`) tekee muutoksista luettavampia.
- Attribuutin historia tulee Home Assistantin `recorder`-tietokannasta, jonka oletusarvoinen säilytysaika on 10 päivää – `hours_to_show: 7d` mahtuu siihen. Jos anturi on rajattu tallennuksen ulkopuolelle, katkoviiva jää tyhjäksi – käytä silloin omaa hintasensoria.
- Hinnan yksikön vaihto (`€/kWh` ↔ `c/kWh`) kertoo kaikki kolme sarjaa sadalla; päivitä myös akselin otsikko.
- `refresh_interval` on sekunteina. Integraatio päivittää anturit valitun päivityksen liipaisimen mukaan, joten kovin tiheä päivitys ei tuo uutta tietoa.
