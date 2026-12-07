# Vacuum Scheduler

Listbyggda städpass per profil (Normal/Semester) som styr en Roborock-dammsugare
via segment-städning. Ett pass triggas av **närvaro, inte klockslag**: när
huset varit tomt en stund körs passets rum, med det antal varv och det
dammsug/mopp-läge du valt. Byggd i två delar:

1. **`custom_components/vacuum_scheduler/`** – riktig HA-integration. Lagrar
   rum (segment-ID ↔ namn) och pass (Normal/Semester) i `.storage`, lyssnar på
   en närvaroentitet och startar `vacuum.send_command app_segment_clean` när
   huset varit tomt i `away_delay_minutes`.
2. **`custom_components/vacuum_scheduler/www/vacuum-scheduler-card.js`** –
   listbyggaren (vanilla JS, ingen byggkedja): klicka på ett pass för att
   välja rum, antal varv och läge. Integrationen serverar filen själv och
   pinnar den som en egen flik i sidomenyn – inget manuellt kopierings- eller
   resurssteg behövs.

## Installation

Kräver Home Assistant 2024.7 eller senare.

1. Installera filerna på ett av två sätt:
   - **Via HACS:** öppna HACS → menyn med tre punkter → **Anpassade
     repositories**. Lägg till `https://github.com/Cebbas/vacuum_scheduler`
     med typen **Integration**, sök sedan upp Vacuum Scheduler och ladda ner.
   - **Manuellt:** kopiera `custom_components/vacuum_scheduler/` till
     `<config>/custom_components/vacuum_scheduler/`.
2. Starta om Home Assistant.
3. **Inställningar → Enheter & tjänster → Lägg till integration → Vacuum
   Scheduler.**
   - Välj din `vacuum.*`-entitet.
   - Välj en **närvaroentitet** – t.ex. `zone.home` (antal hemma), en
     `person.*`, `device_tracker.*`, `group.*`, `binary_sensor.*` eller
     `input_boolean.*`. "Ingen hemma" tolkas generiskt: för `zone.*` betyder
     det att antalet är 0, för övriga att state är `not_home`/`off`/`away`.
   - Ange hur många minuter huset ska vara tomt innan ett pass startar
     (standard: 10 min) – så en snabb sopsortering inte triggar städning.
   - Valfritt: välj en `input_boolean` (t.ex. `input_boolean.semester_lage`)
     som styr vilken profil (Normal/Semester) som är aktiv.
   - Nästa steg: lista dina rum som `segment_id,namn` – en rad per rum.

     **Så hittar du segment-ID:n:** kör en manuell rumsstädning per rum från
     Roborock-appen, ett rum i taget, och titta i loggboken/historiken för din
     `vacuum`-entitet (attributet som visar vilket segment som städades). Om
     du redan har jobbat med `app_segment_clean` tidigare har du sannolikt
     redan siffrorna.

   - Efter installation kan du ändra dammsugare/närvaroentitet/väntetid/
     profilväxlare/rum via **Inställningar → Enheter & tjänster → Vacuum
     Scheduler → Konfigurera**.

4. Klart. Listbyggaren dyker upp som **"Vacuum Scheduler" i sidomenyn**
   direkt efter att integrationen har laddats (ingen `www/`-kopiering, ingen
   Lovelace-resurs, inget kort att leta upp/lägga till manuellt). Klicka
   **+ Nytt pass**, välj rum, varv och läge – sparas direkt.

   Om fliken inte syns i sidomenyn direkt: kolla under **Inställningar →
   Sidomeny → Redigera sidomeny** — den kan ha hamnat i "dolda objekt" (samma
   sak händer för alla nya integrationers paneler). Dra upp den, eller starta
   om HA en gång till om den inte listas alls.

   Vill du ändå kunna lägga in listbyggaren som ett vanligt kort i en
   dashboard (t.ex. bredvid andra kort) går det också, med samma
   `type: custom:vacuum-scheduler-card` som tidigare — men resursen behöver
   inte registreras manuellt, integrationen sköter det.

## Vad integrationen gör – och inte gör

Den **bygger och sparar pass, och startar segment-städning när huset varit
tomt tillräckligt länge**. Den rör inte pausa/återuppta-logiken när du kommer
hem mitt i en städning – det är kvar som vanliga HA-automationer (precis som
vi skissade tidigare i konversationen):

```yaml
automation:
  - alias: "Dammsugare - pausa vid hemkomst"
    trigger:
      - trigger: state
        entity_id: zone.home
    condition:
      - condition: numeric_state
        entity_id: zone.home
        above: 0
      - condition: state
        entity_id: vacuum.din_dammsugare
        state: cleaning
    action:
      - action: vacuum.pause
        target:
          entity_id: vacuum.din_dammsugare
      - delay: "00:01:30"
      - action: vacuum.send_command
        target:
          entity_id: vacuum.din_dammsugare
        data:
          command: app_charge
      - action: input_boolean.turn_on
        target:
          entity_id: input_boolean.stadning_avbruten

  - alias: "Dammsugare - återuppta vid ny frånvaro"
    trigger:
      - trigger: numeric_state
        entity_id: zone.home
        below: 1
    condition:
      - condition: state
        entity_id: input_boolean.stadning_avbruten
        state: "on"
    action:
      - action: vacuum.start
        target:
          entity_id: vacuum.din_dammsugare
      - action: input_boolean.turn_off
        target:
          entity_id: input_boolean.stadning_avbruten
```

Lägg `condition: state, entity_id: input_boolean.semester_lage, state: "off"`
på båda om du bara vill ha pausa/återuppta-beteendet under normalläge.

## Testa ett pass direkt

Anropa tjänsten manuellt för att testa utan att vänta på att huset ska bli
tomt:

```yaml
action: vacuum_scheduler.run_block_now
data:
  profile: normal
  block_id: "a1b2c3d4"
```

`block_id` hittar du i attributen på
`sensor.vacuum_scheduler_normal_schedule` (`blocks`-listan).

## Vad som är nytt sen sist

- **Närvarostyrt istället för klockstyrt** – pass triggas av att huset varit
  tomt i `away_delay_minutes`, inte av dag+klockslag. Listbyggaren i
  sidomenyn ersätter den gamla drag-kalendern.
- **Antal varv & läge per pass** – varje pass har `cycles` (1–3, körs som
  upprepade `app_segment_clean`-anrop) och `mode` (dammsug/mopp/bägge).
  **Obs:** den faktiska enhetskommandot för mopp/bägge är inte ihopkopplat
  ännu – det varierar mellan Roborock-modell/integration. Just nu körs alltid
  en vanlig dammsugningsomgång oavsett valt läge, och en varning loggas. Fyll
  i rätt tjänsteanrop i `_apply_clean_mode()` i `__init__.py` när du hittat
  rätt kommando för din modell (samma typ av verifiering som segment-ID:n).
- **Spärr mot dubbelstädning** – varje rum som redan städats någon gång under
  dagen (oavsett vilket pass eller vilken profil) hoppas över om det dyker
  upp i ytterligare ett pass samma dag. Nollställs automatiskt vid midnatt.
  Det gör att flera bortavaro-cykler samma dag inte städar om samma rum.
- **Uppstart medan borta** – är huset redan tomt när HA startar om,
  återupptas nedräkningen där den skulle ha varit (baserat på när
  närvaroentiteten senast ändrades) istället för att vänta en helt ny
  väntetid.
- **Felnotis** – om dammsugarentiteten går in i `error`-state skickas en
  `persistent_notification` med felbeskrivningen, så du vet om ett pass
  avbröts.
- `vacuum_scheduler.run_block_now` ignorerar dubbelstädnings-spärren
  medvetet, så du alltid kan tvinga fram en test-körning oavsett vad som
  redan städats.

## Vad som fortfarande återstår (kräver din riktiga maskin)

- **Verifiera segment-ID-mappningen** – det här går inte att testa utan
  åtkomst till din Roborock. Kör `vacuum_scheduler.run_block_now` på ett
  litet testpass med ett enda rum och se i Roborock-appen att rätt rum
  faktiskt städas. Justera `segment_id` i rumslistan (options-flowet på
  integrationen) om det städar fel rum.
- **Hitta rätt kommando för mopp/bägge-läge** – se ovan under "Antal varv &
  läge per pass". Kolla vilka tjänster din Roborock-integration exponerar
  (Utvecklarverktyg → Tjänster, sök på din `vacuum.*`-entitet) för att hitta
  rätt anrop, fyll sedan i `_apply_clean_mode()`.
- Bygga och testa pausa/återuppta-automationerna ovan i din egen instans.

## Licens

[MIT](LICENSE)
