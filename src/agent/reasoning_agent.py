"""
ReasoningAgent - Razonamiento inteligente con LLM para análisis de consultas

Este módulo reemplaza el ReasoningModule basado en reglas con un agente
que usa LLM para razonar sobre las consultas del usuario y decidir
la mejor estrategia de búsqueda.

Incluye expansión automática de acrónimos para mejorar la recuperación.
"""

from typing import Dict, List, Any, Optional, Tuple
import logging
from dataclasses import dataclass
import json
from pathlib import Path

logger = logging.getLogger(__name__)


@dataclass
class ReasoningResult:
    """Resultado del análisis de razonamiento"""
    intentions: List[str]  # Intenciones detectadas (puede ser múltiple)
    search_strategy: str  # Estrategia de búsqueda a usar
    tools_to_use: List[str]  # Herramientas a utilizar en orden
    extracted_identifiers: List[str]  # Códigos, IDs, números específicos extraídos
    search_queries: List[str]  # Consultas optimizadas para búsqueda
    missing_info: List[str]  # Información faltante que necesita
    detail_level: str  # Nivel de detalle: "low", "medium", "high"
    requires_multi_stage: bool  # Si requiere búsqueda en múltiples etapas
    confidence: float  # Confianza en el análisis (0-1)
    reasoning_trace: str  # Explicación del razonamiento


class ReasoningAgent:
    """
    Agente de razonamiento que usa LLM para analizar consultas
    y decidir estrategias de búsqueda óptimas.
    """
    
    # Intenciones posibles
    INTENTIONS = [
        "BÚSQUEDA_INFORMACIÓN",      # Buscar información general
        "BÚSQUEDA_ESPECÍFICA",        # Buscar algo muy específico
        "COMPARACIÓN",                # Comparar dos o más cosas
        "TROUBLESHOOTING",            # Resolver un problema
        "PROCEDIMIENTO",              # Explicar cómo hacer algo
        "SEGUIMIENTO",                # Continuar conversación previa
        "CLARIFICACIÓN",              # Aclarar algo mencionado antes
        "EXPLORACIÓN",                # Explorar un tema amplio
    ]
    
    # Herramientas disponibles
    AVAILABLE_TOOLS = [
        "semantic_search",    # Búsqueda por similitud semántica
        "keyword_search",     # Búsqueda por palabras clave exactas
        "hybrid_search",      # Combinación de ambas
        "metadata_search",    # Búsqueda por metadatos (nombre de documento)
        "graph_search",       # Búsqueda por relaciones
    ]
    
    def __init__(self, llm_client, acronym_dict_path: Optional[str] = None):
        """
        Inicializa el agente de razonamiento.
        
        Args:
            llm_client: Cliente LLM para generación
            acronym_dict_path: Ruta al diccionario de acrónimos (opcional)
        """
        self.llm_client = llm_client
        self.acronym_dict = self._load_acronym_dictionary(acronym_dict_path)
        logger.info(f"ReasoningAgent initialized with {len(self.acronym_dict)} acronyms")
    
    def analyze_query(
        self,
        query: str,
        conversation_history: List[Dict[str, str]],
        available_tools: Optional[List[str]] = None
    ) -> ReasoningResult:
        """
        Analiza una consulta y determina la mejor estrategia.
        
        Args:
            query: Consulta del usuario
            conversation_history: Historial de conversación
            available_tools: Herramientas disponibles (None = todas)
        
        Returns:
            ReasoningResult con la estrategia determinada
        """
        logger.info(f"Analyzing query: {query[:100]}...")
        
        # Expandir acrónimos en la consulta
        expanded_query, found_acronyms = self._expand_acronyms(query)
        if found_acronyms:
            logger.info(f"Expanded acronyms: {found_acronyms}")
        
        # Usar todas las herramientas si no se especifica
        if available_tools is None:
            available_tools = self.AVAILABLE_TOOLS
        
        # Construir prompt de razonamiento con query expandida
        reasoning_prompt = self._build_reasoning_prompt(
            expanded_query, conversation_history, available_tools
        )
        
        # Generar análisis con LLM
        try:
            result = self.llm_client.generate(
                query=reasoning_prompt,
                context="",
                system_prompt=self._get_system_prompt(),
                max_tokens=1000,
                temperature=0.1  # Baja temperatura para razonamiento consistente
            )
            
            # Parsear respuesta JSON
            analysis = self._parse_reasoning_response(result['answer'])
            
            logger.info(f"Reasoning complete - Intentions: {analysis.intentions}, "
                       f"Strategy: {analysis.search_strategy}")
            
            return analysis
            
        except Exception as e:
            logger.error(f"Error in reasoning analysis: {e}")
            # Fallback a estrategia por defecto
            return self._get_default_strategy(query)
    
    def _build_reasoning_prompt(
        self,
        query: str,
        history: List[Dict[str, str]],
        available_tools: List[str]
    ) -> str:
        """Construye el prompt para el análisis de razonamiento"""
        
        # Formatear historial
        history_str = ""
        if history:
            history_str = "\n".join([
                f"Usuario: {turn['user']}\nAsistente: {turn['assistant'][:200]}..."
                for turn in history[-3:]  # Últimos 3 turnos
            ])
        
        prompt = f"""Analiza la siguiente consulta del usuario y determina la mejor estrategia de búsqueda.

CONSULTA ACTUAL:
{query}

HISTORIAL DE CONVERSACIÓN:
{history_str if history_str else "No hay historial previo"}

HERRAMIENTAS DISPONIBLES:
{', '.join(available_tools)}

INTENCIONES POSIBLES:
{', '.join(self.INTENTIONS)}

Analiza y responde en formato JSON con la siguiente estructura:
{{
    "intentions": ["intención1", "intención2"],  // Puede ser múltiple
    "search_strategy": "single_stage|multi_stage|comparative|exploratory",
    "tools_to_use": ["tool1", "tool2"],  // En orden de uso
    "extracted_identifiers": ["id1", "id2"],  // Códigos, IDs, números específicos extraídos
    "search_queries": ["query1", "query2"],  // Consultas optimizadas para búsqueda
    "missing_info": ["info1", "info2"],  // Información que falta
    "detail_level": "low|medium|high",
    "requires_multi_stage": true|false,
    "confidence": 0.0-1.0,
    "reasoning_trace": "Explicación breve del razonamiento"
}}

CRITERIOS DE DECISIÓN:
1. Si la consulta menciona términos técnicos específicos → usar keyword_search
2. Si busca conceptos o ideas → usar semantic_search
3. Si compara múltiples cosas → usar multi_stage con múltiples herramientas
4. Si continúa conversación previa → considerar contexto del historial
5. Si es exploratoria o amplia → usar hybrid_search
6. **PRIORIDAD MÁXIMA: Si menciona un documento específico por nombre → usar metadata_search**

DETECCIÓN DE CONSULTAS SOBRE DOCUMENTOS ESPECÍFICOS (PRIORIDAD MÁXIMA):
- Patrones que indican consulta sobre documento específico:
  * "resume/resumen/resumir el documento X"
  * "qué contiene/dice el documento X"
  * "información del documento X"
  * "busca en el documento X"
  * "contenido del documento X"
  * Cualquier mención de nombres como "DF_Gadea2.0_X.X", "ECOFI - X", etc.

- Cuando detectes estos patrones:
  1. Extraer el nombre del documento completo en "extracted_identifiers"
  2. Usar "metadata_search" como ÚNICA herramienta (no combinar con otras)
  3. Crear search_queries con el nombre exacto del documento
  4. Marcar search_strategy como "single_stage"
  5. IMPORTANTE: La herramienta se llama "metadata_search", NO "metadata_filter"

- Ejemplos CORRECTOS:
  * "resume el documento DF_Gadea2.0_1.2 ECOFI - Cuentas a Pagar v2.0" →
    - extracted_identifiers: ["DF_Gadea2.0_1.2 ECOFI - Cuentas a Pagar v2.0"]
    - tools_to_use: ["metadata_search"]  ← CORRECTO
    - search_queries: ["DF_Gadea2.0_1.2 ECOFI - Cuentas a Pagar v2.0"]
    - search_strategy: "single_stage"
  
  * "qué contiene el documento CFIN" →
    - extracted_identifiers: ["CFIN"]
    - tools_to_use: ["metadata_search"]  ← CORRECTO
    - search_queries: ["CFIN"]
    - search_strategy: "single_stage"

NOTA CRÍTICA: Cuando detectes una consulta sobre un documento específico, SIEMPRE usa "metadata_search" como herramienta, NO uses "metadata_filter", "semantic_search", "hybrid_search" ni ninguna otra.

EXTRACCIÓN DE IDENTIFICADORES:
- Si la consulta contiene códigos numéricos (ej: "código 01823994", "ID 12345") → extraerlos en "extracted_identifiers"
- Si hay identificadores específicos → crear consultas de búsqueda optimizadas que incluyan SOLO el identificador
- Para búsquedas de códigos/IDs → usar keyword_search con el identificador extraído
- Ejemplo: "cuál es la entidad con código 01823994" → extracted_identifiers: ["01823994"], search_queries: ["01823994"]

Responde SOLO con el JSON, sin texto adicional."""

        return prompt
    
    def _get_system_prompt(self) -> str:
        """Retorna el system prompt para el agente de razonamiento"""
        return """Eres un agente de razonamiento experto en análisis de consultas y estrategias de búsqueda.
Tu tarea es analizar consultas de usuarios y determinar la mejor estrategia para recuperar información relevante.

Debes ser:
- Preciso en la identificación de intenciones
- Estratégico en la selección de herramientas
- Consciente del contexto conversacional
- Capaz de detectar información faltante

Responde siempre en formato JSON válido."""
    
    def _parse_reasoning_response(self, response: str) -> ReasoningResult:
        """
        Parsea la respuesta JSON del LLM.
        
        Args:
            response: Respuesta del LLM
        
        Returns:
            ReasoningResult parseado
        """
        try:
            # Extraer JSON si está envuelto en markdown
            if "```json" in response:
                response = response.split("```json")[1].split("```")[0].strip()
            elif "```" in response:
                response = response.split("```")[1].split("```")[0].strip()
            
            # Parsear JSON
            data = json.loads(response)
            
            return ReasoningResult(
                intentions=data.get('intentions', ['BÚSQUEDA_INFORMACIÓN']),
                search_strategy=data.get('search_strategy', 'single_stage'),
                tools_to_use=data.get('tools_to_use', ['hybrid_search']),
                extracted_identifiers=data.get('extracted_identifiers', []),
                search_queries=data.get('search_queries', []),
                missing_info=data.get('missing_info', []),
                detail_level=data.get('detail_level', 'medium'),
                requires_multi_stage=data.get('requires_multi_stage', False),
                confidence=data.get('confidence', 0.7),
                reasoning_trace=data.get('reasoning_trace', 'Análisis automático')
            )
            
        except json.JSONDecodeError as e:
            logger.error(f"Error parsing JSON response: {e}")
            logger.debug(f"Response was: {response}")
            # Fallback
            return ReasoningResult(
                intentions=['BÚSQUEDA_INFORMACIÓN'],
                search_strategy='single_stage',
                tools_to_use=['hybrid_search'],
                extracted_identifiers=[],
                search_queries=[],
                missing_info=[],
                detail_level='medium',
                requires_multi_stage=False,
                confidence=0.5,
                reasoning_trace='Fallback debido a error de parsing'
            )
    
    def _get_default_strategy(self, query: str) -> ReasoningResult:
        """
        Retorna una estrategia por defecto en caso de error.
        
        Args:
            query: Consulta del usuario
        
        Returns:
            ReasoningResult con estrategia por defecto
        """
        logger.warning("Using default reasoning strategy")
        
        return ReasoningResult(
            intentions=['BÚSQUEDA_INFORMACIÓN'],
            search_strategy='single_stage',
            tools_to_use=['hybrid_search'],
            extracted_identifiers=[],
            search_queries=[],
            missing_info=[],
            detail_level='medium',
            requires_multi_stage=False,
            confidence=0.5,
            reasoning_trace='Estrategia por defecto debido a error en análisis'
        )
    
    def should_ask_clarification(self, reasoning: ReasoningResult) -> bool:
        """
        Determina si se debe pedir clarificación al usuario.
        
        Args:
            reasoning: Resultado del análisis
        
        Returns:
            True si se debe pedir clarificación
        """
        # NO pedir clarificación para consultas de saludo o exploración general
        if "EXPLORACIÓN" in reasoning.intentions:
            logger.info("Skipping clarification for exploratory query")
            return False
        
        # NO pedir clarificación si hay herramientas disponibles para usar
        if reasoning.tools_to_use and len(reasoning.tools_to_use) > 0:
            logger.info("Skipping clarification - tools available to use")
            return False
        
        # Pedir clarificación solo si:
        # 1. Confianza MUY baja (< 0.3 en lugar de 0.4)
        # 2. Falta información crítica Y no es exploratoria
        # 3. No hay herramientas identificadas
        
        if reasoning.confidence < 0.3:
            logger.info(f"Requesting clarification due to low confidence: {reasoning.confidence}")
            return True
        
        if len(reasoning.missing_info) > 3:  # Aumentado de 2 a 3
            logger.info(f"Requesting clarification due to missing info: {reasoning.missing_info}")
            return True
        
        return False
    
    def generate_clarification_question(
        self,
        reasoning: ReasoningResult,
        query: str
    ) -> str:
        """
        Genera una pregunta de clarificación basada en el análisis.
        
        Args:
            reasoning: Resultado del análisis
            query: Consulta original
        
        Returns:
            Pregunta de clarificación
        """
        if reasoning.missing_info:
            missing = ", ".join(reasoning.missing_info)
            return f"Para ayudarte mejor, necesito saber: {missing}"
        
        if reasoning.confidence < 0.4:
            return "Tu consulta es un poco ambigua. ¿Podrías reformularla o dar más detalles?"
        
        return "¿Podrías proporcionar más contexto sobre tu consulta?"
    
    def _load_acronym_dictionary(self, dict_path: Optional[str] = None) -> Dict[str, Dict]:
        """
        Carga el diccionario de acrónimos.
        
        Args:
            dict_path: Ruta al diccionario (None = usar ruta por defecto)
        
        Returns:
            Diccionario de acrónimos
        """
        if dict_path is None:
            # Ruta por defecto
            dict_path = Path(__file__).parent.parent.parent / "config" / "acronyms_manual.json"
        
        try:
            with open(dict_path, 'r', encoding='utf-8') as f:
                data = json.load(f)
                return data.get('acronyms', {})
        except FileNotFoundError:
            logger.warning(f"Acronym dictionary not found at {dict_path}")
            return {}
        except Exception as e:
            logger.error(f"Error loading acronym dictionary: {e}")
            return {}
    
    def _expand_acronyms(self, query: str) -> Tuple[str, Dict[str, str]]:
        """
        Expande acrónimos en la consulta agregando sus términos completos.
        
        Args:
            query: Consulta original
        
        Returns:
            Tupla (query_expandida, acrónimos_encontrados)
        """
        if not self.acronym_dict:
            return query, {}
        
        found_acronyms = {}
        expanded_terms = []
        
        # Buscar acrónimos en la consulta
        query_upper = query.upper()
        for acronym, info in self.acronym_dict.items():
            # Buscar el acrónimo como palabra completa
            if f" {acronym.upper()} " in f" {query_upper} " or \
               query_upper.startswith(f"{acronym.upper()} ") or \
               query_upper.endswith(f" {acronym.upper()}"):
                
                found_acronyms[acronym] = info['full_name']
                
                # Agregar nombre completo
                expanded_terms.append(info['full_name'])
                
                # Agregar términos relacionados
                if 'related_terms' in info:
                    expanded_terms.extend(info['related_terms'])
        
        # Construir query expandida
        if expanded_terms:
            # Eliminar duplicados manteniendo orden
            unique_terms = []
            seen = set()
            for term in expanded_terms:
                term_lower = term.lower()
                if term_lower not in seen and term_lower not in query.lower():
                    unique_terms.append(term)
                    seen.add(term_lower)
            
            if unique_terms:
                expanded_query = f"{query} {' '.join(unique_terms)}"
                logger.debug(f"Query expanded from '{query}' to '{expanded_query}'")
                return expanded_query, found_acronyms
        
        return query, found_acronyms
