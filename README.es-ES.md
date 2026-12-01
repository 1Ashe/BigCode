# BigCode

Un Coding Agent inspirado en Claude Code. Debido a que nano, mimo y small ya estaban en uso, se llamó Big.

## Preparación del Entorno

```bash
conda create -n bigcode python=3.12
conda activate bigcode
pip install -e .
```

## Configuración

### 1. Establecer la variable de entorno de la API Key

```bash
export DEEPSEEK_API_KEY="sk-..."
```

### 2. Configurar el modelo en `~/.bigcode/models.json`

```json
{
  "default_model": "deepseek:deepseek-v4-pro",
  "providers": {
    "deepseek": {
      "base_url": "https://api.deepseek.com/anthropic",
      "api_key_env": "DEEPSEEK_API_KEY",
      "models": {
        "deepseek-v4-pro": {
          "id": "deepseek-v4-pro",
          "context_window": 1000000
        }
      }
    }
  }
}
```

- `default_model` — Modelo utilizado por defecto, el formato es `nombre_del_proveedor:clave_del_modelo`.
- `providers.<name>.base_url` — Dirección de la API.
- `providers.<name>.api_key_env` — Nombre de la variable de entorno correspondiente a la API Key.
- `providers.<name>.models` — Lista de modelos disponibles para ese proveedor.

Para protocolos compatibles con OpenAI, simplemente establece `protocol` como `"openai"`.

## Ejecución

```bash
bigcode repl
```

Ingresa `/help` para ver los comandos disponibles.
