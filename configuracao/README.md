# Modelos de configuração

Exemplos para configurar os acessos do NexoFlow. Copie `secrets_config.example.py` para `secrets_config.py` na raiz da instalação e preencha com suas próprias credenciais.

Configure cada perfil com os acessos Weni e API correspondentes. Para publicar pelo Windows, confirme o [publicador PostgreSQL](../docs/OPERACAO_WINDOWS_VPS.md) do segmento e ambiente e a exclusividade de escrita. Se o Hub for o responsável, mantenha o Windows sem escrita.

O exemplo de webhook é opcional. Consulte o [guia de instalação](../docs/README%20INSTALACAO.md). Os modelos não incluem acessos reais.

A Recompra FARMA usa a base geral mesmo em cargas pequenas ou quando o modo automático normalmente dispensaria a listagem; dados insuficientes ficam pendentes. Isso não troca os tokens, destinos ou regras de consulta dos demais módulos. Guarde os arquivos preenchidos apenas na instalação local.
