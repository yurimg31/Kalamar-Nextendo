# Kalamar-Nextendo for Windows

This community edition lets you visit the Splatoon 3 plaza, open the in-game lobby and play through Nextendo. Kalamar community servers are available through the launcher's server settings. Kalamar-Nextendo is an independent fan project.

## Instalar no Windows

1. Baixe **Kalamar-Nextendo-Windows-x64.zip** na [página de versões](https://github.com/yurimg31/Kalamar-Nextendo/releases), extraia o ZIP em uma pasta e abra **Install.cmd**.
2. Selecione a instalação do jogo preparada pelo Kalamar. Ela contém as pastas **tools** e **work**. O instalador reaproveita as ferramentas locais. Reserve espaço para uma cópia da versão online e para a compilação.
3. Se o Kalamar já tiver os dados extraídos da versão **12.0.1**, o instalador os reutiliza. Se você só tiver outra versão, selecione seus arquivos do jogo base, da atualização **12.0.1** e das chaves quando solicitado. A primeira instalação prepara o motor localmente e pode levar vários minutos.
4. Abra **Kalamar-Nextendo** pelo atalho na área de trabalho. Na aba **Play**, escolha **Open Nextendo Plaza** e autorize sua conta no navegador. Entre no lobby dentro do jogo. Na primeira execução, o jogo pode pedir a criação do personagem e o tutorial.

Quem já usa a edição 0.1.0 pode aguardar a verificação do atalho ou executar o novo **Install.cmd** agora. Selecione a mesma instalação do Kalamar para continuar com o personagem e o perfil anteriores. A edição 0.1.1 prepara os arquivos 12.0.1 em uma pasta separada antes de trocar a versão do atalho.

## Updates

Starting with edition 0.1.2, setup reads the player profile location from the installed edition when updating. On a first installation, setup can import a saved character from an earlier Nextendo test build or the official Kalamar installation on the same PC. Close the game before importing and choose the folder with the progress you want. Setup copies the save and its player ID together. If you skip the import, the game creates a new character. Game progress lives on the PC. Signing in to Nextendo alone does not transfer that save to another PC.

The desktop shortcut checks the community GitHub releases up to twice a day. It verifies the release asset against the SHA-256 digest supplied by GitHub and switches versions after local setup succeeds. The previous installation stays on disk. Your Nextendo player profile is kept across releases. The official Kalamar launcher continues to use its own update channel.

The community branch tracks official Kalamar releases through merge proposals. Changes reach community installations after a maintainer resolves any compatibility issues, tests the result and publishes a community release. The online mode checks Nextendo's signed game catalog at launch and fetches its current network configuration and regional schedules. Support for a different required game version or a changed protocol needs a compatible engine release and the player's matching game files.

## Local files

The launcher and its settings live under `%LOCALAPPDATA%\Kalamar-Nextendo`. The game, profile and diagnostics live under `nextendo-community` inside the selected Kalamar installation. Release archives contain the launcher, source code and support libraries. Each player supplies their own game data. Keep account credentials, game dumps, console keys, saves and diagnostic logs private.
