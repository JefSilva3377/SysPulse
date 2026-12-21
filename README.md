# SysPulse

Monitor e otimizador de sistema para **Windows 10/11**, com interface moderna (tema escuro, janela sem bordas) construída em **Python + pywebview**. Mostra em tempo real tudo o que está rodando e consumindo o seu hardware e permite agir: finalizar processos, gerenciar serviços e inicialização, limpar arquivos temporários e liberar memória RAM.

---

## Download rápido (sem instalar nada)

1. Abra a página **[Releases](../../releases/latest)** deste repositório e baixe **`SysPulse-win64.zip`**.
2. Extraia o `.zip` numa pasta fixa (ex.: `C:\Ferramentas\SysPulse`). **Não** rode de dentro do `.zip`.
3. Abra **`SysPulse.exe`** e aceite o pedido de administrador (UAC).
4. Se o Windows mostrar *"O Windows protegeu o computador"*: **Mais informações › Executar assim mesmo** (o `.exe` não tem assinatura digital).

**Num PC novo, tudo já vem configurado.** Na primeira vez que o SysPulse abre (como administrador), ele sozinho:

- instala o driver **PawnIO**, que lê a temperatura da CPU. O instalador oficial e assinado vem junto em `vendor\PawnIO\`;
- aplica o **perfil** (`perfil.json`, junto do `SysPulse.exe`): os ajustes do Avançado, o **Timer 0,5 ms** e o **"Iniciar com o Windows e manter tudo ativo"**.

Alguns ajustes (HAGS, nomes 8.3) só valem depois de **reiniciar o PC uma vez**.

| O quê | Como |
|---|---|
| **Atualizar o perfil** | Aba **Avançado** › **Exportar perfil**: grava o `perfil.json` ao lado do `SysPulse.exe` (copie para o repositório para o próximo `.zip` levar). |
| **Aplicar outro perfil** | Aba **Avançado** › **Importar perfil**. |
| **WebView2 Runtime** | Já vem no Windows 11 e na maioria dos Windows 10. Se a janela abrir em branco, instale o *Evergreen Runtime* em [developer.microsoft.com/microsoft-edge/webview2](https://developer.microsoft.com/microsoft-edge/webview2/). |
| **GPU NVIDIA** | Driver NVIDIA instalado (traz o `nvidia-smi`). |
| **Atalho na Área de Trabalho** | Clique com o botão direito em `SysPulse.exe` › *Enviar para* › *Área de trabalho*. |

> O **X** da janela não fecha o app: ele continua rodando perto do relógio (necessário para manter o Timer 0,5 ms). Para fechar de vez: botão direito no ícone da bandeja › **Sair**.

---

## O que o SysPulse faz

### Visão geral (dashboard)
- **CPU**: uso total e por núcleo (todos os threads lógicos), frequência atual, trocas de contexto e interrupções.
- **Memória**: RAM em uso/disponível, swap (pagefile) e percentuais, com gráficos de histórico.
- **GPU NVIDIA** (via `nvidia-smi`): utilização, VRAM usada/total, temperatura, consumo (W), limite de energia, ventoinha e clocks.
- **Disco**: leitura/escrita em tempo real (MB/s), totais acumulados e ocupação de cada unidade.
- **Rede**: download/upload em tempo real, totais e interfaces ativas.
- Contadores globais de **processos, threads e handles**, bateria (notebooks), tempo ligado (uptime).

### Análise
Ao abrir o app, uma análise completa roda **em segundo plano** (começa alguns segundos depois, para não pesar na abertura) e mostra uma lista de sugestões **priorizadas** por gravidade: *crítico*, *aviso*, *sugestão* e *ok*. O botão **Analisar novamente** refaz tudo a qualquer momento.

- **O que é verificado**: uso de CPU e RAM (com os processos que mais consomem), memória virtual (carga confirmada) e arquivo de paginação, espaço livre em cada disco, quanto a Limpeza pode liberar, programas na inicialização, ajustes de boot seguros, temperaturas e desgaste dos SSDs, processos sem assinatura ou com assinatura inválida, plano de energia, ajustes recomendados da aba **Avançado**, antivírus (Defender ou outro), tempo sem reiniciar, reinicialização pendente, suporte da versão do Windows e se o app está como administrador.
- **Nota geral de 0 a 100** (Ótimo, Bom, Atenção, Crítico) e uma nota por categoria (Desempenho, Memória, Armazenamento, Limpeza, Inicialização, Temperatura, Segurança, Sistema). Pontos críticos pesam mais e limitam a nota; sugestões opcionais quase não descontam.
- **Nada é aplicado automaticamente**: a análise só lê o sistema. Cada sugestão traz o detalhe com os números reais e um botão que leva à aba certa ou executa a ação (limpar, liberar memória, aplicar ajustes de boot seguros…) **somente depois da sua confirmação**.

### Processos (gerenciador completo)
- Lista com PID, pai, nome, **CPU % normalizado (0–100 da máquina inteira)**, memória RSS/privada, status, usuário, threads, I/O de leitura/escrita, prioridade e hora de início.
- **Ícone real** de cada executável, **descrição** do arquivo (ex.: "Google Chrome") e coluna **Local** com a pasta (clique no ícone de pasta para abrir).
- Coluna **Origem**, pela assinatura digital do arquivo: **Kernel** (núcleo do Windows), **Windows** (arquivo do sistema assinado pela Microsoft Windows), **Microsoft** (Office, Edge, Teams…), **Assinado** (terceiro confiável, com o nome do fabricante: NVIDIA, Google, Valve…), **Sem assinatura** e **Assinatura inválida** (em vermelho: arquivo adulterado ou certificado ruim). Uma barra colorida mostra a proporção de cada tipo, e os chips filtram a lista.
- A verificação de assinatura roda em segundo plano e fica em cache (`%APPDATA%\SysPulse\sigcache.json`); só a primeira abertura demora alguns segundos.
- Ordenação por qualquer coluna, busca instantânea por nome/PID/usuário/empresa/pasta, filtros por origem, pausa da atualização.
- Painel de detalhes com a seção **Arquivo** (descrição, empresa, produto, versão, assinatura e pasta) e também: executável, linha de comando, pasta de trabalho, pai, filhos, handles, afinidade de CPU, tempos de CPU, conexões de rede abertas e arquivos abertos.
- Ações: **finalizar**, **finalizar árvore** (processo + filhos), **suspender/retomar**, **alterar prioridade** (ocioso → tempo real), abrir local do arquivo, pesquisar o processo on-line, reiniciar o Explorer.

### Desempenho
Gráficos dedicados (90 pontos de histórico) de CPU, RAM, GPU, disco e rede.

### Temperaturas
- Medidores em tempo real de **GPU** (temperatura, uso, ventoinha, potência, clocks, VRAM), **discos** (temperatura de cada SSD/HDD e desgaste — requer administrador), **CPU** e **placa-mãe**.
- Histórico de até 1 hora (5 min / 15 min / 1 h), mínimo/média/máximo, limites de **atenção** e **crítico** ajustáveis por sensor, com alerta na tela.
- **Temperatura da CPU (agora funcionando):** placas X99 / Xeon não informam a temperatura do processador ao Windows. O SysPulse lê os sensores pelo **LibreHardwareMonitor** (DLLs já incluídas em `vendor\LibreHardwareMonitor\`) com o driver **PawnIO**. Requisitos:
  - executar o SysPulse **como administrador** (o driver de kernel só carrega elevado);
  - ter o **PawnIO** instalado ([pawnio.eu](https://pawnio.eu/)). **Em outros PCs é preciso instalá-lo** antes, senão a temperatura da CPU aparece como indisponível (o restante dos sensores continua funcionando).

### Benchmark
- **CPU 1 núcleo** e **todos os núcleos** (SHA-256, zlib, inteiros; mostra o escalonamento), **RAM** (leitura/escrita/cópia em GB/s), **disco sequencial** e **aleatório 4K** (escolha a unidade e o tamanho; arquivo temporário apagado ao final), **GPU WebGL** (FPS e GFLOPS estimados) e **suíte completa** com nota geral.
- Histórico com seu melhor resultado e comparação com valores de referência.
- **Teste de estresse** de CPU e/ou RAM com duração ajustável; para sozinho se algum sensor chegar ao nível crítico.

### Rede
- Todas as conexões TCP/UDP com processo dono, endereço local/remoto e estado (ESTABLISHED, LISTEN, TIME_WAIT...).
- Interfaces com IP, velocidade de link, estado e tráfego acumulado.
- Limpar cache DNS (`ipconfig /flushdns`).

### Velocidade da internet
- Teste de **ping**, **oscilação (jitter)**, **download** e **upload** no servidor de teste mais próximo (Cloudflare).
- Várias conexões simultâneas e descarte dos primeiros 1,5 s de cada etapa (como os medidores profissionais); ponteiro e gráfico ao vivo; histórico dos últimos testes.

### Saúde dos discos
- Estado de cada SSD/HD (**Saudável / Atenção / Crítico**), **vida útil restante**, **temperatura**, **horas ligado**, **total gravado** e a tabela completa de atributos **S.M.A.R.T.** (exige administrador).
- Alerta para setores realocados, pendentes ou irrecuperáveis e para atributos abaixo do limite do fabricante.

### Bandeja e início com o Windows
- O **X** esconde a janela; o SysPulse fica perto do relógio. Clique no ícone para abrir; botão direito › **Sair** para fechar.
- **Iniciar com o Windows e manter tudo ativo** (aba Avançado): tarefa agendada no logon, como administrador e sem UAC; reaplica os ajustes ligados e o Timer 0,5 ms.

### Serviços
Lista de todos os serviços do Windows (status, tipo de inicialização, PID, descrição) com **iniciar / parar / reiniciar** e alteração do tipo de inicialização (automático / manual / desabilitado).

### Inicialização
Itens que sobem com o Windows (registro `Run` do usuário e da máquina, inclusive 32 bits, e pastas *Startup*), com **habilitar / desabilitar** (mesmo mecanismo do Gerenciador de Tarefas, `StartupApproved`) e **remover** entradas de registro.

### Limpeza
Varredura com tamanho e quantidade de arquivos por categoria, seleção individual e limpeza em um clique:

| Categoria | Caminho | Precisa de admin? |
|---|---|---|
| Temporários do usuário | `%TEMP%` | Não |
| Temporários do Windows | `C:\Windows\Temp` | **Sim** |
| Prefetch | `C:\Windows\Prefetch` | **Sim** |
| Itens recentes / jump lists | `%APPDATA%\Microsoft\Windows\Recent` | Não |
| Cache de miniaturas e ícones | `thumbcache_*.db`, `iconcache_*.db` | Não |
| Cache do Windows Update | `C:\Windows\SoftwareDistribution\Download` | **Sim** |
| Otimização de Entrega | cache do *Delivery Optimization* | **Sim** |
| Relatórios de erro (WER) | `%LOCALAPPDATA%` e `%ProgramData%\...\WER` | Não |
| Despejos de memória | `CrashDumps`, `Minidump`, `MEMORY.DMP` | Não |
| Logs do Windows | `C:\Windows\Logs` | **Sim** |
| Cache de navegadores | Chrome, Edge, Brave, Vivaldi, Firefox, Opera | Não |
| Cache de shaders DirectX / NVIDIA | `D3DSCache`, `NVIDIA\DXCache`, `GLCache` | Não |
| Cache de Internet (INetCache / WebCache) | `%LOCALAPPDATA%\Microsoft\Windows\INetCache`, logs do WebCache | Não |
| Logs de instalação e drivers | `Panther`, `inf`, `Logs\MoSetup`, `SoftwareDistribution`, `Microsoft.NET` (*.log) | **Sim** |
| Logs de apps do usuário | `SettingSync`, `ThumbCacheToDelete`, cache do cliente RDP | Não |
| Service Workers e extensões dos navegadores | `Service Worker\Database`, `ScriptCache`, `Storage\ext` (Chrome, Edge, Brave, Vivaldi) | Não |
| Firefox: startupCache | `Profiles\*\startupCache` | Não |
| Fila de impressão travada | `System32\spool\PRINTERS` (reinicia o Spooler) | **Sim** |
| Lixeira | todas as unidades | Não |

As categorias da segunda metade da tabela, o botão **Fechar navegadores** (encerra Chrome/Edge/Firefox/Brave/Vivaldi/Opera antes da limpeza) e os **Ajustes de boot** abaixo foram incorporados a partir dos scripts pessoais de otimização (`Otimização LoveSupremus`), convertidos para rotinas seguras: nenhum `takeown`/`icacls`, nada de apagar `*.log` da unidade inteira, junções nunca são seguidas e arquivos em uso são pulados.

### Otimizar
- **Liberar memória RAM**: esvazia o *working set* de todos os processos acessíveis e, como administrador, limpa também a **standby list** (cache de arquivos do sistema). Mostra quanto foi liberado.
- Limpar área de transferência, limpar DNS, reiniciar Explorer.
- Atalhos para ferramentas do Windows: Gerenciador de Tarefas, Monitor de Recursos, msconfig, Limpeza de Disco, Serviços, Gerenciador de Dispositivos, Gerenciamento de Disco, Desfragmentador, Opções de Energia, Programas e Recursos, Visualizador de Eventos, Monitor de Desempenho, Propriedades do Sistema, Conexões de Rede, Editor do Registro, winver.
- Energia: bloquear, suspender, reiniciar, desligar.
- **Ajustes de boot (bcdedit)**: painel com interruptores que mostram o estado atual de cada ajuste e permitem aplicar ou reverter individualmente (exige administrador e reinicialização). Classificados por risco:
  - *Seguro*: não forçar HPET, desativar dynamic tick, timers sintéticos, timeout do menu de boot = 0, animação/logo/mensagens/círculo do boot, menu de boot padrão, quietboot. Botão **Aplicar todos os seguros**.
  - *Atenção*: desativar entropia do TPM no boot (pode afetar BitLocker).
  - *Risco alto*: DEP em OptOut (reduz segurança) e desligar o hypervisor (quebra WSL2, Docker, Hyper-V, Sandbox e Segurança Baseada em Virtualização). Pedem confirmação explícita.

### Avançado
Otimização avançada **reversível**, um ajuste por vez. Cada ajuste mostra o **estado atual real** lido do sistema, o que faz, por que vale (ou não) a pena, se exige administrador ou reinício e um selo de **recomendado** quando faz sentido para este PC. Nada é aplicado automaticamente.

- **Grupos**: Energia, GPU, Latência, Rede, Privacidade, Apps, Armazenamento, Memória e Visual.
- **Nível de risco** em cada ajuste: *baixo*, *médio* ou *alto*. Os de risco maior pedem confirmação explícita.
- **Backups automáticos desligados por padrão**: nenhum arquivo de backup é criado ao mexer (Avançado, boot/bcdedit, inicialização); desligar, **Reverter** e **Reverter tudo** usam os valores padrão do Windows. Para religar, grave `"backups": true` em `%APPDATA%\SysPulse\settings.json` (aí o valor original vai para `adv_backup.json`).
- **Reverter**: sem backup (padrão) o ajuste volta ao padrão do Windows; com backups ligados, volta exatamente ao valor salvo. **Reverter tudo** desfaz todos de uma vez.
- **Ponto de restauração**: botão para criar um ponto de restauração do Windows (*SysPulse - antes dos ajustes*) antes de começar.
- **Diagnóstico de latência**: tempo de CPU em DPC e ISR (% e taxa por segundo), falhas de página graves por segundo, trocas de contexto, resolução atual do timer do Windows (atual/mínima/máxima), plano de energia, agendamento de GPU acelerado por hardware (HAGS), Modo de Jogo, compressão de memória, TRIM e arquivo de paginação.
- **Modo MSI** (*Message Signaled Interrupts*): mostra quais dispositivos PCI de GPU, rede, armazenamento e USB usam MSI e permite ligar/desligar por dispositivo (risco médio, exige reinício).
- **Apps pré-instalados**: lista curada de apps dispensáveis que vêm com o Windows, com remoção só para o usuário atual (reinstaláveis pela Microsoft Store). Store, Calculadora, Fotos, Terminal, drivers e componentes do sistema nunca entram na lista.
- **Timer Resolution 0,5 ms**: interruptor que pede ao Windows a resolução de timer de 0,5 ms (melhora a precisão de *frame pacing* e de limitadores de FPS em alguns jogos). Vale **enquanto o SysPulse estiver aberto**; ao fechar o app, o Windows volta ao padrão sozinho. Opções:
  - **Ativar ao abrir**: liga o timer automaticamente sempre que o SysPulse abrir;
  - **Medir precisão**: mede quanto um `Sleep(1)` realmente demora, para comparar com o timer ligado e desligado.
  - **Opção global (só Windows 11)**: no Windows 11 a resolução pedida por um programa vale só para ele; esta opção (registro, exige administrador e reinício) faz o pedido valer para o sistema todo, como era no Windows 10. Reversível como os demais ajustes.
- **Ferramentas profissionais**: atalhos para a página oficial de download de LatencyMon, Process Explorer, Autoruns, RAMMap, Windows Performance Toolkit, CapFrameX, NVIDIA Profile Inspector e MSI Utility (lista fixa, nunca links arbitrários).
- **Evitamos de propósito** (não existem no app, e a aba explica por quê):
  - *Desligar o Microsoft Defender*: o ganho é mínimo e o PC fica exposto; prefira exclusões para pastas de jogos.
  - *Desligar o arquivo de paginação*: programas e jogos fecham com "memória insuficiente" mesmo com RAM livre, e o Windows deixa de gravar despejos de falha.
  - *Forçar o HPET desligado*: resultados inconsistentes e às vezes piores; o padrão do Windows já escolhe o melhor relógio (o ajuste de boot seguro apenas remove o "forçar HPET").
  - *Desligar o Hyper-Threading*: perde desempenho em multitarefa e na maioria dos jogos atuais.
  - *Prioridade "Tempo real"*: pode travar mouse, teclado, áudio e disco.
  - *Limpar a standby list o tempo todo*: joga fora cache útil e aumenta as leituras de disco; a liberação de memória do SysPulse é manual.
  - *Centenas de ajustes de registro sem medir*: na maioria são placebo, alguns têm efeitos colaterais e ficam difíceis de desfazer.
  - *ISOs modificadas do Windows*: removem atualizações e proteções e têm origem duvidosa.
  - *Desligar as mitigações de CPU* (Spectre/Meltdown): expõe a ataques em troca de um ganho pequeno nas CPUs atuais.

### Sistema
Ficha completa: hostname, usuário, versão/build do Windows, CPU (núcleos físicos/lógicos, frequência máxima), RAM total, GPUs, discos, interfaces de rede, hora de boot, uptime, versão do Python e se está rodando como administrador.

---

## Requisitos

- **Windows 10 (1809+) ou Windows 11**, 64 bits.
- (Só para rodar pelo código-fonte) **Python 3.10 ou superior** (testado com 3.11) ([python.org](https://www.python.org/downloads/)) — marque **"Add python.exe to PATH"** na instalação.
- **WebView2 Runtime** (Microsoft Edge WebView2). Já vem no Windows 11 e na maioria dos Windows 10 atualizados; se faltar, veja *Solução de problemas*.
- Pacotes Python (instalados por `instalar_dependencias.bat`):
  - `psutil` — coleta de processos, CPU, memória, disco, rede e serviços
  - `pywebview` — janela nativa com o front-end HTML/CSS/JS
  - `pywin32` — privilégios, serviços, bandeja e APIs do Windows
  - `pythonnet` — sensores de temperatura pelo LibreHardwareMonitor
- GPU: leitura de GPU usa `nvidia-smi` (instalado junto com o driver NVIDIA). Sem placa NVIDIA, o painel de GPU fica oculto.

## Instalação

1. Extraia/copie a pasta `SysPulse` para onde quiser (ex.: `C:\Ferramentas\SysPulse`).
2. Dê um clique duplo em **`instalar_dependencias.bat`** (equivale a `python -m pip install -r requirements.txt`).
3. (Opcional) Clique duplo em **`Criar atalho na Area de Trabalho.bat`** para criar os atalhos **SysPulse** e **SysPulse (Admin)** na Área de Trabalho.

## Como executar

| Modo | Como | Quando usar |
|---|---|---|
| **Padrão (administrador)** | `SysPulse.bat`, atalho *SysPulse* ou `pythonw app.py` — **o app pede o UAC sozinho ao abrir** e reinicia elevado | Uso normal: acesso completo a tudo (Prefetch, Windows\Temp, serviços, boot, standby list). Se você cancelar o UAC, ele abre como usuário padrão. |
| **Sem elevação** | `pythonw app.py --no-elevate` | Quando não quiser o aviso do UAC; recursos elevados ficam bloqueados e há o botão **"Reiniciar como administrador"** na barra de título. |
| Linha de comando | `python app.py --debug` (abre DevTools) | Desenvolvimento / diagnóstico. |

Os `.bat` procuram `pythonw.exe` no PATH e nas pastas padrão de instalação do Python; se não acharem, usam `python.exe`. Se as dependências não estiverem instaladas, o próprio `SysPulse.bat` oferece instalá-las.

### Distribuir para outra pessoa
1. Gere o executável com **`build_exe.bat`** (PyInstaller).
2. Compacte em `.zip` a **pasta inteira** `dist\SysPulse` (o `SysPulse.exe` sozinho não funciona: ele precisa da pasta `_internal` ao lado).
3. Quem receber extrai o `.zip` em qualquer pasta e abre o `SysPulse.exe` (não precisa de Python).

- **Requisitos**: Windows 10 ou 11 **64 bits** com o **WebView2 Runtime** (já vem no Windows 11 e na maioria dos Windows 10 atualizados; veja *Solução de problemas*).
- **Aviso do SmartScreen**: como o `.exe` não tem assinatura digital, o Windows pode mostrar "O Windows protegeu o computador". Clique em **Mais informações › Executar assim mesmo**.
- **Temperatura da CPU**: no outro PC é preciso instalar o **PawnIO** e abrir o SysPulse como **administrador** (o exe já pede o UAC ao abrir). Sem isso, todo o resto funciona e só a temperatura da CPU fica indisponível.

### Recursos que exigem administrador
- Limpeza de **Prefetch**, **C:\Windows\Temp**, **cache do Windows Update**, **Otimização de Entrega** e **Logs do Windows** (os cartões aparecem com o selo *admin* e ficam bloqueados sem elevação).
- **Standby list** (cache de arquivos) na liberação de memória — sem admin só o esvaziamento de working sets é feito.
- **Iniciar / parar / reiniciar serviços** e mudar o tipo de inicialização.
- Habilitar/desabilitar/remover itens de inicialização da **máquina (HKLM)** — os do usuário (HKCU) funcionam sem admin.
- Finalizar processos de outros usuários/sistema, ver detalhes (linha de comando, arquivos abertos) de processos protegidos.
- Esvaziar working set de processos do sistema.

## Atalhos de teclado

| Tecla | Ação |
|---|---|
| `1` – `9` | Troca de página (1 Visão geral, 2 Processos, 3 Desempenho, 4 Rede, 5 Serviços, 6 Inicialização, 7 Limpeza, 8 Otimizar, 9 Sistema) |
| `Ctrl+F` | Foca a busca da página atual (processos, serviços, conexões...) |
| `F5` | Força a atualização da página atual |
| `Del` | Finaliza o processo selecionado (pede confirmação) |
| `Esc` | Fecha menu de contexto / modal |

## Segurança e cuidados

- **Arquivos em uso são pulados**: a limpeza nunca força a exclusão de arquivos abertos por outro programa; eles contam como "erros" no resumo e podem ser removidos em uma próxima limpeza (feche navegadores antes de limpar o cache deles).
- **Prefetch é reconstruído automaticamente** pelo Windows. Logo após a limpeza, a primeira abertura de alguns programas pode ser um pouco mais lenta até o cache ser refeito.
- **Cache de shaders (DirectX/NVIDIA)** é recriado pelos jogos; a primeira execução após a limpeza pode ter *stutters* enquanto os shaders são recompilados. Pode ocupar dezenas de GB, por isso é uma das maiores economias de espaço.
- **Cache do Windows Update**: limpe só se não houver atualização em andamento (o Windows baixa de novo o que precisar).
- **Junções e links simbólicos não são seguidos**: a limpeza percorre apenas pastas reais, nunca o destino de um link/junção dentro de uma pasta temporária.
- **Finalizar processos do sistema** (`csrss`, `wininit`, `lsass`, `svchost` etc.) pode travar ou reiniciar o Windows. Use *Pesquisar on-line* antes de finalizar algo desconhecido.
- **Prioridade "Tempo real"** pode travar a máquina se o processo consumir 100% de CPU; prefira "Alta".
- **Desabilitar serviços** pode quebrar recursos (rede, áudio, Windows Update). Prefira "Manual" a "Desabilitado" quando tiver dúvida.
- Itens de inicialização são desabilitados (não apagados) pelo mesmo mecanismo do Gerenciador de Tarefas e podem ser reabilitados a qualquer momento; **Remover** apaga a entrada do registro de forma permanente.
- O app não envia nenhum dado para a internet (a única exceção é o botão *Pesquisar on-line*, que abre o navegador).

## Solução de problemas

**A janela não abre e nada acontece**
Rode `python app.py` em um Prompt de Comando para ver o erro. Causas comuns: dependências não instaladas (execute `instalar_dependencias.bat`) ou WebView2 ausente (abaixo).

**"pythonw não encontrado" / "Python não foi encontrado"**
O Python não está no PATH. Reinstale marcando *Add python.exe to PATH*, ou use o `py` launcher: `py -3 app.py`. Os `.bat` também procuram em `%LOCALAPPDATA%\Programs\Python\Python3*`.

**WebView2 Runtime (Windows 10)**
O pywebview usa o Microsoft Edge WebView2. Se aparecer erro de WebView2/EdgeChromium ou a janela abrir em branco, instale o *Evergreen Bootstrapper* em <https://developer.microsoft.com/microsoft-edge/webview2/> e abra o app novamente.

**`ModuleNotFoundError: No module named 'win32api'`**
Execute `python -m pip install --upgrade pywin32` e, se persistir, `python -m pywin32_postinstall -install` (como administrador).

**O painel de GPU não aparece**
A leitura usa `nvidia-smi`. Verifique se o driver NVIDIA está instalado e se `nvidia-smi` funciona em um Prompt de Comando. GPUs AMD/Intel não são lidas nesta versão.

**Cartões de limpeza bloqueados / "Acesso negado"**
São recursos que exigem administrador. Abra pelo `SysPulse (Administrador).bat` ou use o botão *Reiniciar como administrador* dentro do app.

**O antivírus alertou**
Finalizar processos, alterar inicialização e limpar a standby list são operações que alguns antivírus consideram sensíveis. O código é aberto, está todo nesta pasta (`backend.py`, `app.py`, `ui/`) e pode ser auditado; adicione a pasta às exceções se necessário.

**Valores de CPU por processo zerados na primeira atualização**
Normal: o percentual é calculado entre duas leituras; a partir do segundo ciclo (2,5 s) os valores aparecem.

## Estrutura do projeto

```
SysPulse/
├── app.py                              # ponto de entrada (cria a janela pywebview)
├── backend.py                          # classe Api: coleta e ações do sistema
├── tweaks.py                           # ajustes de boot (bcdedit), fila de impressão, fechar navegadores
├── fastproc.py                         # lista de processos rápida (NtQuerySystemInformation)
├── procmeta.py                         # ícone, descrição, pasta e assinatura dos executáveis
├── sensors.py                          # temperaturas e sensores (nvidia-smi, discos, LHM, ACPI, PDH)
├── bench.py                            # benchmarks e teste de estresse
├── gpu_fallback.py                     # GPU via contadores PDH (sem nvidia-smi)
├── advisor.py                          # aba Análise: verificações somente leitura, nota e sugestões
├── advanced.py                         # aba Avançado: ajustes, diagnóstico, MSI, timer, manter ajustes ativos
├── speedtest.py                        # aba Velocidade: ping, jitter, download e upload
├── diskhealth.py                       # aba Discos: S.M.A.R.T. e saúde dos SSDs/HDs
├── tray.py                             # ícone na bandeja (X esconde a janela)
├── settings_store.py                   # preferências em %APPDATA%\SysPulse\settings.json
├── ui/                                 # front-end (index.html, styles.css, app.js, extras.js/css)
│   ├── advisor.js / advisor.css        # aba Análise
│   ├── advanced.js / advanced.css      # aba Avançado
│   ├── speedtest.js / diskhealth.js    # abas Velocidade e Discos
│   └── dashtemps.js                    # temperaturas nos cartões da Visão geral
├── vendor/LibreHardwareMonitor/        # LibreHardwareMonitorLib + dependências (temperatura da CPU, usa PawnIO)
├── vendor/PawnIO/PawnIO_setup.exe      # instalador oficial do PawnIO 2.2 (redistribuível sem modificação)
├── perfil.json                         # perfil aplicado sozinho num PC novo
├── tests/                              # testes (pytest)
├── SysPulse.spec / build_exe.bat       # gerar o .exe (PyInstaller)
├── requirements.txt
├── SysPulse.bat                        # iniciar (sem console)
├── SysPulse (Administrador).bat        # iniciar elevado (UAC)
├── instalar_dependencias.bat
├── Criar atalho na Area de Trabalho.bat / .ps1
└── README.md
```

## Licença
Uso pessoal e livre. Sem garantias: use as funções de limpeza e finalização por sua conta e risco.
