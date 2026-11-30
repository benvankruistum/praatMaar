# Recente transcripts per bestemming — kort ontwerp

- **Status:** goedgekeurd (Ben, 2026-11-29, in chat)
- **Vervolg op:** `2026-08-10-recent-transcripts-tray-product.md`

## Intent / waarom

Het tray/pill-submenu **Recente transcripts** mengt nu de standaardmap en
álle directory-bestemmingen in één lijst van 5, met identieke datum/tijd-labels.
Gebruikers kunnen niet zien welke regel bij welke bestemming hoort en kopiëren
daardoor de verkeerde opname (gemeld door Ben, 2026-11-29). Fix: de lijst volgt
de actieve bestemming, met een label erboven dat die bestemming toont.

## Gedrag

1. Bovenaan het submenu komt een niet-klikbare labelregel met de actieve
   bestemming: `Bestemming: <naam>`, of `Bestemming: Standaard` zonder actieve
   bestemming. Vertaald in nl/en/de.
2. De items eronder komen alléén uit de map van de actieve bestemming:
   - geen actieve bestemming → alleen de standaard-transcriptsmap;
   - directory-bestemming (`file_mode=new`) → alleen die map;
   - onbekende actieve naam (verouderde config) → gedraagt zich als standaard.
3. Append-bestemming actief → label + bestaande empty-state-regel
   (`tray.recent_transcripts.empty`). Geen parsen van het append-bestand
   (bewust buiten scope, net als in FR-09 van de oorspronkelijke spec).
4. Het menu wordt al bij elk openen opnieuw opgebouwd (`aboutToShow`), dus
   bestemmingswissel werkt zonder extra verversing. Pill-contextmenu deelt
   dezelfde opbouw.

## Overwogen aanpakken

- **Lijst volgt actieve bestemming + label (gekozen):** lost de verwarring op
  bij de bron; sluit aan op hoe gebruikers bestemmingen mentaal gebruiken.
- Gemengde lijst houden met bron per item of groepskopjes: meer regels,
  blijft twee bronnen door elkaar tonen; afgewezen in gesprek.

## Niet-doelen

- Geen append-bestand parsen; geen beheer/preview; geen nieuwe config-keys.

## Aan de bouwer

- `destinations.directory_save_paths` verliest zijn laatste afnemer en wordt
  verwijderd (incl. test) — call van de uitwerker, geen gedragseis.
