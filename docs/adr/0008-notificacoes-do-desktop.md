# ADR 0008: Notificações do desktop

**Status:** proposto · **Data:** 2026-12-27 · **Origem:** issue #68

## Contexto

O PRD (F8 e F12) pede notificações nativas no Ubuntu/GNOME, sem fadiga, respeitando o Não Perturbe e independentes do indicador. Não há daemon (ADR 0002), os alertas são avaliados ao fim das coletas (ADR 0006), o `gi` é do Python do sistema (ADR 0007) e o METREO ainda não instala um arquivo `.desktop`.

## Decisão

- **Quem dispara:** a avaliação dos alertas, em `after_collect`, que cobre as coletas, os subprocessos da TUI e `alerts pace`. As consultas não notificam.
- **Mecanismo:** `org.freedesktop.Notifications` por D-Bus, num auxiliar rodado com `/usr/bin/python3 -I`, com o texto pelo stdin e um ambiente só com `DBUS_SESSION_BUS_ADDRESS` e `XDG_RUNTIME_DIR`. Urgência normal, sem ação, link nem `desktop-entry`.
- **Camada:** `interfaces/notifications`, que só a CLI importa. `interfaces/notifications/backend.py` e `interfaces/gnome/backend.py` são os únicos que importam `gi`.
- **No máximo uma vez:** verificar o serviço, reivindicar com `dedup.claim` e só então enviar. A consulta dos já reivindicados não usa trava.
- **Limites:** eventos de até 1 h, no máximo 10 por gatilho, 3 s para verificar e 5 s para enviar.
- **Preferência:** única, ligada por padrão, em `alerts/notifications.json`, lida uma vez por entrega.

## Alternativas consideradas

- `Gio.Notification`: o GNOME Shell 50.1 recusa a de um aplicativo sem `.desktop` instalado, e ela não devolve erro de entrega a quem envia.
- `notify-send` ou `gdbus`: receberiam o texto por `argv`.
- Identificar o aplicativo com `desktop-entry`: o GNOME Shell apaga as notificações quando o processo que as enviou sai, e exigiria um processo residente.
- Entrega pelo processo do indicador: dependeria dele.
- Reivindicar depois do envio: arriscaria duplicata entre processos.
- Reivindicar sem verificar o serviço: uma coleta por SSH ou cron consumiria os eventos.
- Consultar o Não Perturbe no METREO: duplicaria a regra do sistema.

## Consequências

Uma notificação que falhe depois da reivindicação é perdida. Sem gatilho, não há notificação. O METREO não aparece nas configurações de notificação do GNOME; o empacotamento pode rever isso junto com o `.desktop`. O CI não testa o serviço real.
