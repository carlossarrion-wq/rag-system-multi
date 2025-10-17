# Multi-Application RAG System

## Descripción General

Este proyecto implementa un sistema RAG (Retrieval-Augmented Generation) multi-aplicación avanzado que permite gestionar múltiples dominios de conocimiento con configuraciones independientes. El sistema está diseñado para proporcionar respuestas precisas y contextualizadas utilizando documentos técnicos almacenados en AWS, con soporte para contenido multimodal (texto e imágenes).

### Características Principales

- **Multi-aplicación**: Soporte para múltiples aplicaciones con índices, configuraciones y prompts independientes
- **Contenido Multimodal**: Procesamiento de texto e imágenes con embeddings multimodales
- **Razonamiento Avanzado**: Análisis inteligente de consultas para determinar estrategias de búsqueda óptimas
- **Búsqueda Híbrida**: Combinación de búsqueda vectorial y por palabras clave con fusión RRF
- **Streaming**: Respuestas en tiempo real con soporte de streaming
- **Puntuación de Confianza**: Evaluación automática de la confianza en las respuestas
- **Infraestructura AWS**: Integración completa con servicios AWS (Bedrock, OpenSearch, S3)

### Aplicaciones Soportadas

1. **GADEA**: Sistema de gestión empresarial GADEA
2. **PDS**: Plataforma Digital de Servicios de UFD (Unión Fenosa Distribución)

## Modelo de Razonamiento

```
┌─────────────────┐    ┌──────────────────┐    ┌───────────────-──┐
│   User Query    │───▶│ Reasoning Agent  │───▶│ Tool Orchestrator│
└─────────────────┘    └──────────────────┘    └────────────────-─┘
                              │                          │
                              ▼                          ▼
                    ┌──────────────────┐    ┌─────────────────────┐
                    │ Query Analysis   │    │ Search Strategy     │
                    │ - Intentions     │    │ - Single/Multi-stage│
                    │ - Identifiers    │    │ - Tool Selection    │
                    │ - Missing Info   │    │ - Parallel Execution│
                    └──────────────────┘    └─────────────────────┘
                                                       │
                                                       ▼
┌─────────────────┐    ┌──────────────────┐    ┌─────────────────┐
│   LLM Client    │◀───│ Result Fusion    │◀───│   Retrievers    │
│ (Claude 3 Haiku)│    │ (RRF Algorithm)  │    │ - Hybrid Search │
└─────────────────┘    └──────────────────┘    │ - Semantic      │
         │                                     │ - Metadata      │
         ▼                                     │ - Graph         │
┌─────────────────┐                            └─────────────────┘
│ Final Response  │
│ + Confidence    │
│ + Sources       │
└─────────────────┘
```

### Flujo de Procesamiento

1. **Análisis de Consulta**: El Reasoning Agent analiza la consulta del usuario para determinar intenciones, extraer identificadores y evaluar la estrategia óptima
2. **Orquestación de Herramientas**: El Tool Orchestrator ejecuta las herramientas de búsqueda seleccionadas en paralelo o secuencialmente
3. **Recuperación de Documentos**: Los retrievers especializados buscan en OpenSearch usando diferentes estrategias
4. **Fusión de Resultados**: Los resultados se combinan usando Reciprocal Rank Fusion (RRF)
5. **Generación de Respuesta**: Claude genera la respuesta final con puntuación de confianza
6. **Respuesta Estructurada**: Se devuelve la respuesta con fuentes, confianza y metadatos

## Arquitectura de Despliegue en AWS

```
┌────────────────────────────────────────────────────────────────┐
│                        AWS Cloud Infrastructure                │
├────────────────────────────────────────────────────────────────┤
│                                                                │
│  ┌─────────────┐    ┌──────────────┐    ┌─────────────────┐    │
│  │    EC2      │    │   Bedrock    │    │   OpenSearch    │    │
│  │             │    │              │    │                 │    │
│  │ RAG System  │◀──▶│ Claude Haiku │    │ Vector Store    │    │
│  │ - Chat      │    │     +        │    | - gadea index   │    │
│  │ - Ingestion │    │ Titan Embed  │    │ - pds index     │    │
│  │ - Reasoning │    │ Multimodal   │    │ - Hybrid Search │    │
│  └─────────────┘    └──────────────┘    └─────────────────┘    │
│         │                                        ▲             │
│         ▼                                        │             │
│  ┌─────────────┐    ┌──────────────┐             │             │
│  │     S3      │    │ PostgreSQL   │             │             │
│  │             │    │   (RDS)      │             │             │
│  │ Documents:  │    │              │             │             │
│  │ - GADEA     │    │ Metadata     │─────────────┘             │
│  │ - PDS       │    │ Tracking     │                           │
│  │ - ...       │    │              │                           │
│  └─────────────┘    └──────────────┘                           │
│                                                                │
└────────────────────────────────────────────────────────────────┘
```

### Componentes de Infraestructura

- **EC2**: Servidor principal que ejecuta el sistema RAG
- **Amazon Bedrock**: 
  - Claude 3 Haiku para generación de respuestas
  - Titan Embeddings para vectorización multimodal
- **OpenSearch**: 
  - Almacén vectorial con índices separados por aplicación
  - Búsqueda híbrida (vectorial + texto)
- **S3**: 
  - Almacenamiento de documentos por aplicación
  - Backups y logs
- **PostgreSQL (RDS)**: Metadatos y tracking de documentos

## Componentes Principales

### 1. Chat Interface (`scripts/multi_app_chat.py`)
- **Propósito**: Interfaz conversacional principal del sistema
- **Características**:
  - Soporte multi-aplicación con cambio dinámico
  - Streaming de respuestas en tiempo real
  - Comandos especiales (help, switch, info, apps)
  - Gestión de memoria conversacional

### 2. Ingestion Manager (`scripts/multi_app_aws_ingestion_manager.py`)
- **Propósito**: Gestión completa del ciclo de vida de documentos
- **Funcionalidades**:
  - Escaneo e indexación de documentos S3
  - Limpieza de chunks huérfanos
  - Eliminación por patrones, rutas o IDs
  - Tracking de versiones de documentos
  - Listado de estado completo

### 3. Reasoning Agent (`src/agent/reasoning_agent_fixed.py`)
- **Propósito**: Análisis inteligente de consultas
- **Capacidades**:
  - Detección de intenciones múltiples
  - Extracción de identificadores específicos
  - Determinación de estrategias de búsqueda
  - Generación de consultas optimizadas
  - Detección de consultas conversacionales

### 4. Tool Orchestrator (`src/agent/tool_orchestrator.py`)
- **Propósito**: Coordinación de herramientas de búsqueda
- **Estrategias**:
  - Single-stage: Ejecución paralela de herramientas
  - Multi-stage: Ejecución secuencial con refinamiento
  - Comparative: Múltiples consultas comparativas
  - Exploratory: Búsqueda diversificada

### 5. Hybrid Retriever (`src/retrieval/hybrid_retriever_fixed.py`)
- **Propósito**: Búsqueda híbrida avanzada
- **Técnicas**:
  - Búsqueda vectorial con embeddings
  - Búsqueda por texto con multi_match
  - Fusión RRF (Reciprocal Rank Fusion)
  - Soporte para contenido multimodal

### 6. LLM Client (`src/generation/llm_client_fixed.py`)
- **Propósito**: Integración con Claude 3 Haiku via Bedrock
- **Características**:
  - Generación con y sin streaming
  - Soporte multimodal (texto + imágenes)
  - Extracción automática de confianza
  - Prompt caching para optimización
  - Manejo de citas y fuentes

### 7. OpenSearch Indexer (`src/indexing/multi_app_opensearch_indexer.py`)
- **Propósito**: Indexación de documentos en OpenSearch
- **Funcionalidades**:
  - Chunking configurable por aplicación
  - Embeddings multimodales
  - Metadatos de aplicación
  - Gestión de índices separados

## Soporte Multi-Aplicación

### Configuración por Aplicación

Cada aplicación tiene su propia configuración independiente:

```yaml
applications:
  gadea:
    name: "GADEA System"
    s3:
      bucket: "rag-system-gadea-eu-west-1"
    opensearch:
      index_name: "rag-documents-gadea"
    rag_system:
      chunking:
        chunk_size: 1500
        chunk_overlap: 225
    system_prompt: |
      [Prompt especializado para GADEA]
  
  pds:
    name: "PDS - Plataforma Digital de Servicios UFD"
    s3:
      bucket: "rag-system-pds-ufd-eu-west-1"
    opensearch:
      index_name: "rag-documents-pds"
    rag_system:
      chunking:
        chunk_size: 1300
        chunk_overlap: 200
    system_prompt: |
      [Prompt especializado para PDS]
```

### Aislamiento de Datos

- **Índices Separados**: Cada aplicación usa su propio índice OpenSearch
- **Buckets S3 Independientes**: Documentos almacenados en buckets separados
- **Filtros de Aplicación**: Todas las consultas incluyen filtros por `application_id`
- **Tracking Independiente**: Archivos de tracking separados por aplicación

## Parámetros de Configuración

### Configuración Global AWS

```yaml
aws:
  region: eu-west-1
  profile: default
```

### Configuración Bedrock

```yaml
bedrock:
  region: eu-west-1
  embedding_model: amazon.titan-embed-image-v1
  embedding_dimension: 1024
  batch_size: 10
  multimodal:
    enabled: true
    max_image_size_mb: 2
    target_image_size: 1024
    image_quality: 85
  llm_model: eu.anthropic.claude-3-haiku-20240307-v1:0
  max_tokens: 8192
  temperature: 0.7
  top_p: 0.9
  retry:
    max_attempts: 3
    backoff_multiplier: 2
    initial_delay: 1
  prompt_caching:
    enabled: true
    default_ttl: "5m"
    cache_system_prompt: true
    cache_context_documents: true
    min_tokens_to_cache: 2048
    track_metrics: true
```

### Configuración OpenSearch

```yaml
opensearch:
  endpoint: "vpc-rag-opensearch-clean-qodnaopeuroal2f6intbz7i5xy.eu-west-1.es.amazonaws.com"
  use_ssl: true
  verify_certs: true
  connection_class: "RequestsHttpConnection"
  vpc_access: true
  timeout: 30
```

### Configuración PostgreSQL

```yaml
postgresql:
  enabled: true
  host: "rag-postgres.czuimyk2qu10.eu-west-1.rds.amazonaws.com"
  port: 5432
  database: "ragdb"
  user: "raguser"
```

### Configuraciones por Aplicación

#### GADEA
```yaml
rag_system:
  chunking:
    chunk_size: 1500
    chunk_overlap: 225
    separators: ["\n\n", "\n", " ", ""]
  search:
    similarity_threshold: 0.75
    max_results: 8
    hybrid_search: true
  generation:
    context_window: 3000
    max_response_tokens: 1000
    include_sources: true
```

#### PDS
```yaml
rag_system:
  chunking:
    chunk_size: 1300
    chunk_overlap: 200
    separators: ["\n\n", "\n", " ", ""]
  search:
    similarity_threshold: 0.70
    max_results: 8
    hybrid_search: true
  generation:
    context_window: 2800
    max_response_tokens: 900
    include_sources: true
```

### Configuración de Logging

```yaml
logging:
  level: "INFO"
  format: "%(asctime)s - %(name)s - %(levelname)s - %(message)s"
  file: "/home/ec2-user/rag-system/logs/rag_system.log"
  max_file_size: "10MB"
  backup_count: 5
```

### Configuración de Entorno

```yaml
environment:
  name: "production"
  debug: false
  max_concurrent_requests: 10
  request_timeout: 30
```

## Características Avanzadas

### 1. Contenido Multimodal
- **Embeddings Multimodales**: Titan Embeddings procesa texto e imágenes conjuntamente
- **Análisis Visual**: Claude 3 Haiku analiza imágenes y las describe en las respuestas
- **Indexación Especializada**: Chunks especiales para documentos con imágenes

### 2. Razonamiento Inteligente
- **Detección de Intenciones**: Identifica múltiples intenciones en una consulta
- **Estrategias Adaptativas**: Selecciona la mejor estrategia según el tipo de consulta
- **Extracción de Identificadores**: Reconoce códigos, IDs y referencias específicas

### 3. Búsqueda Híbrida Avanzada
- **Fusión RRF**: Combina resultados vectoriales y de texto usando Reciprocal Rank Fusion
- **Múltiples Retrievers**: Semantic, Hybrid, Metadata y Graph search
- **Filtrado por Aplicación**: Garantiza aislamiento de datos entre aplicaciones

### 4. Puntuación de Confianza
- **Extracción Automática**: Analiza las respuestas para extraer niveles de confianza
- **Factores Múltiples**: Considera calidad, cobertura, consistencia y especificidad
- **Rangos Definidos**: 90-100% (alta), 75-89% (media-alta), 60-74% (media), etc.

### 5. Optimizaciones de Rendimiento
- **Prompt Caching**: Cache de prompts del sistema y contexto de documentos
- **Ejecución Paralela**: Herramientas de búsqueda ejecutadas en paralelo
- **Streaming**: Respuestas en tiempo real para mejor experiencia de usuario

## Ejemplos de Uso

### Ejecutar Chat Interface

```bash
# Chat básico con aplicación por defecto
python3 scripts/multi_app_chat.py

# Chat con aplicación específica
python3 scripts/multi_app_chat.py --app gadea

# Chat con streaming habilitado
python3 scripts/multi_app_chat.py --app pds --stream

# Listar aplicaciones disponibles
python3 scripts/multi_app_chat.py --list-apps
```

### Gestión de Documentos

```bash
# Indexar documentos de una aplicación
python3 scripts/multi_app_aws_ingestion_manager.py --app gadea scan

# Limpiar chunks huérfanos
python3 scripts/multi_app_aws_ingestion_manager.py --app pds clean

# Ver estado de documentos
python3 scripts/multi_app_aws_ingestion_manager.py --app gadea list

# Eliminar documentos por patrón
python3 scripts/multi_app_aws_ingestion_manager.py --app pds remove-pattern ".*old.*"
```

### Comandos del Chat

- `help`: Mostrar comandos disponibles
- `switch <app_name>`: Cambiar a otra aplicación
- `info`: Información de la aplicación actual
- `apps`: Listar aplicaciones disponibles
- `quit/exit/bye`: Salir del chat

## Estructura del Proyecto

```
rag-system-multi/
├── config/
│   └── multi_app_config.yaml          # Configuración multi-aplicación
├── scripts/
│   ├── multi_app_chat.py              # Interfaz de chat
│   └── multi_app_aws_ingestion_manager.py  # Gestión de documentos
├── src/
│   ├── agent/
│   │   ├── reasoning_agent_fixed.py   # Análisis de consultas
│   │   ├── tool_orchestrator.py       # Coordinación de herramientas
│   │   └── advanced_conversational_agent.py
│   ├── generation/
│   │   └── llm_client_fixed.py        # Cliente Claude 3 Haiku
│   ├── retrieval/
│   │   ├── hybrid_retriever_fixed.py  # Búsqueda híbrida
│   │   └── specialized_retrievers.py  # Retrievers especializados
│   ├── indexing/
│   │   └── multi_app_opensearch_indexer.py  # Indexación OpenSearch
│   ├── ingestion/
│   │   └── document_loader.py         # Carga de documentos
│   └── utils/
│       ├── multi_app_config_manager.py # Gestión de configuración
│       └── connection_manager.py      # Conexiones AWS
├── data/
│   ├── documents/                     # Documentos locales
│   └── memory/                        # Memoria conversacional
└── logs/                              # Archivos de log
```

## Requisitos del Sistema

- Python 3.8+
- AWS CLI configurado
- Acceso a servicios AWS (Bedrock, OpenSearch, S3, RDS)
- Dependencias Python (ver requirements.txt)

## Instalación y Configuración

1. **Clonar el repositorio**
2. **Instalar dependencias**: `pip3 install -r requirements.txt`
3. **Configurar AWS CLI**: `aws configure`
4. **Actualizar configuración**: Editar `config/multi_app_config.yaml`
5. **Crear índices**: Ejecutar ingestion manager para cada aplicación
6. **Probar sistema**: Ejecutar chat interface

## Monitoreo y Métricas

El sistema incluye logging detallado y métricas de rendimiento:

- **Logs de Aplicación**: Almacenados en `/logs/`
- **Métricas de Cache**: Tracking de eficiencia de prompt caching
- **Estadísticas de Búsqueda**: Tiempos de respuesta y relevancia
- **Métricas de Confianza**: Distribución de niveles de confianza

## Consideraciones de Seguridad

- **Aislamiento de Aplicaciones**: Datos completamente separados por aplicación
- **Acceso VPC**: OpenSearch en VPC privada
- **Cifrado**: Datos cifrados en tránsito y reposo
- **Autenticación AWS**: Uso de roles y políticas IAM

---

*Este sistema RAG multi-aplicación representa una solución empresarial completa para la gestión de conocimiento técnico con capacidades avanzadas de IA y arquitectura escalable en AWS.*
