# ISO 25010 Audit Tool

Ferramenta modular para auditoria de qualidade de software em projetos Java,
baseada nos modelos de qualidade da norma **ISO/IEC 25010**.

## Módulos

| Módulo | Característica ISO 25010 | Métricas |
|--------|--------------------------|----------|
| I  | Manutenibilidade | Complexidade Ciclomática (McCabe), CBO, Duplicação |
| II | Eficiência de Desempenho | Tempo de resposta, latência sob carga (100/500/1000/5000) |
| III | Confiabilidade / Testabilidade | Cobertura de linhas (JaCoCo) |
| IV | Relatório | HTML imprimível + JSON de métricas |

## Requisitos

- Python 3.9+
- Java 11+ no PATH (para Módulos II e III)
- Maven ou Gradle no PATH (para Módulos II e III)
- Git no PATH (para clonar repositórios remotos)

## Instalação

```bash
pip install -r requirements.txt
```

## Uso

```bash
# Repositório local (já clonado manualmente)
python main.py /caminho/para/repo

# Repositório remoto (a ferramenta clona)
python main.py https://github.com/user/repo.git

# Diretório de saída do relatório
python main.py /caminho/para/repo --output ./reports

# Pular Módulos II e III (análise rápida só com estática)
python main.py /caminho/para/repo --static-only

# Especificar endpoints HTTP para o benchmark (caso autodetect falhe)
python main.py /caminho/para/repo --endpoints /api/users /api/items
```

## Saída

- `reports/report.html` – relatório executivo + detalhamento por arquivo
- `reports/metrics.json` – métricas brutas (útil para CI/CD)
- Console – status de saída resumindo cobertura e complexidade

## Limitações conhecidas

- A análise dinâmica é *best-effort*: nem todo repositório Java é uma aplicação
  executável (libs, por exemplo). Quando não for possível executar, o módulo
  registra `not_applicable` no relatório e segue.
- A duplicação considera blocos de **5 linhas consecutivas idênticas** após
  normalização (strip de espaços, remoção de comentários simples). Renomeações
  de variáveis não são detectadas (Type-1 clones apenas).
- A complexidade considera apenas `if/else if/else` (escopo definido pelo enunciado).

## Estrutura

```
audit-tool/
├── main.py
├── requirements.txt
├── src/
│   ├── repo_manager.py
│   ├── static_analysis/   # Módulo I
│   ├── dynamic_analysis/  # Módulo II
│   ├── coverage/          # Módulo III
│   └── report/            # Módulo IV
└── templates/
    └── report.html.j2
```
