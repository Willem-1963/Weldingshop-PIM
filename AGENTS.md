# Gezamenlijke afsluitprocedure voor PIM en ERP

Als een gebruiker in Codex op deze server expliciet `afsluiten` vraagt, bedoelt die de afsluitprocedure voor zowel Weldingshop PIM als Weldingshop ERP, zoals in `/root/PIM-ERP-veilig-afsluiten.cmd`. Het woord is in dat geval een opdracht om de procedure uit te voeren, niet om alleen uitleg te geven. Leid dit niet af uit het afsluiten van iets anders, zoals een venster of bestelling.

Controleer eerst voor beide repositories de branch, Git-status en wijzigingen, inclusief de inhoud van niet-gevolgde bestanden. De scripts gebruiken `git add -A`: voorkom dat geheimen, databases, backups, privégegevens of niet-gerelateerde wijzigingen onbedoeld worden gecommit of gepusht. Respecteer bestaande wijzigingen en los conflicten zorgvuldig op; vraag alleen om verduidelijking als de bestemming of inhoud van wijzigingen niet veilig kan worden vastgesteld.

Voer vervolgens in `/root/weldingshop-pim` en `/root/weldingshop-erp` afzonderlijk `bash scripts/work-session-end.sh werkdag-afsluiting` uit. Beide stappen bevatten tests en synchronisatie naar `origin/main`. Probeer ERP ook als PIM faalt, zoals het Windows-script doet. Respecteer eventuele vereiste systeemrechten. Meld per project of tests, commit en synchronisatie zijn geslaagd, inclusief de gedeelde commit-hash wanneer beschikbaar; vermeld fouten of resterende wijzigingen. De procedure maakt geen databaseback-up.

Voer de procedure nooit automatisch uit bij het beëindigen van een gesprek; alleen op verzoek van de gebruiker.
