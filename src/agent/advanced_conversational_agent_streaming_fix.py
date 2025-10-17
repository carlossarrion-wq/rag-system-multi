#!/usr/bin/env python3
"""
Patch para habilitar streaming en AdvancedConversationalAgent

Este archivo contiene las modificaciones necesarias para habilitar
el streaming en el AdvancedConversationalAgent.
"""

import sys
import time
from typing import Dict, Any, List, Generator, Union
from pathlib import Path

# Añadir el directorio raíz al path
sys.path.append(str(Path(__file__).parent.parent.parent))

from src.agent.advanced_conversational_agent import AdvancedConversationalAgent, ConversationResponse
from src.agent.advanced_memory import MemoryContext
from src.agent.reasoning_agent_fixed import ReasoningResult

class StreamingConversationResponse:
    """Respuesta de conversación con streaming"""
    
    def __init__(self, 
                 stream_generator: Generator,
                 confidence_score: float,
                 confidence_level: str,
                 confidence_emoji: str,
                 sources: List[Dict[str, Any]],
                 reasoning_trace: List[str],
                 memory_context: str,
                 execution_time: float,
                 metadata: Dict[str, Any]):
        self.stream_generator = stream_generator
        self.confidence_score = confidence_score
        self.confidence_level = confidence_level
        self.confidence_emoji = confidence_emoji
        self.sources = sources
        self.reasoning_trace = reasoning_trace
        self.memory_context = memory_context
        self.execution_time = execution_time
        self.metadata = metadata
        self.answer = ""  # Se llenará con el streaming
    
    def get_stream(self):
        """Obtiene el generador de streaming"""
        return self.stream_generator


class AdvancedConversationalAgentWithStreaming(AdvancedConversationalAgent):
    """Versión extendida del agente con soporte para streaming"""
    
    def process_query(
        self,
        query: str,
        stream: bool = False,
        max_results: int = 10
    ) -> Union[ConversationResponse, StreamingConversationResponse]:
        """
        Procesa una consulta del usuario con análisis completo.
        FIXED: Ahora soporta streaming real.

        Args:
            query: Consulta del usuario
            stream: Si usar streaming
            max_results: Máximo número de resultados de búsqueda

        Returns:
            ConversationResponse o StreamingConversationResponse
        """
        start_time = time.time()

        try:
            # PASO 1: Obtener contexto de memoria
            memory_context = self.memory.get_relevant_context(query, max_turns=5)

            # PASO 2: Análisis de razonamiento
            conversation_history = self._format_memory_for_reasoning(memory_context)
            reasoning_result = self.reasoning_agent.analyze_query(
                query,
                conversation_history=conversation_history
            )

            # PASO 3: Verificar si necesita clarificación
            if self.reasoning_agent.should_ask_clarification(reasoning_result):
                clarification = self.reasoning_agent.generate_clarification_question(reasoning_result, query)
                return self._create_clarification_response(clarification, reasoning_result, time.time() - start_time)

            # PASO 4: Ejecutar estrategia de búsqueda
            orchestration_result = self.tool_orchestrator.execute_strategy(
                reasoning=reasoning_result,
                original_query=query,
                top_k=max_results
            )

            # PASO 5: Procesar citas (antes de generar respuesta)
            processed_sources = self.citation_manager.process_sources(
                orchestration_result.final_results
            )

            # PASO 6: Generar respuesta (con o sin streaming)
            if stream:
                return self._generate_streaming_response(
                    query=query,
                    search_results=orchestration_result.final_results,
                    memory_context=memory_context,
                    reasoning_result=reasoning_result,
                    processed_sources=processed_sources,
                    start_time=start_time
                )
            else:
                # Modo no-streaming (original)
                response_data = self._generate_response_with_confidence(
                    query,
                    search_results=orchestration_result.final_results,
                    memory_context=memory_context,
                    reasoning_result=reasoning_result
                )

                # Crear respuesta final
                final_response = ConversationResponse(
                    answer=response_data['answer'],
                    confidence_score=response_data['confidence_score'],
                    confidence_level=response_data['confidence_level'],
                    confidence_emoji=response_data['confidence_emoji'],
                    sources=processed_sources,
                    reasoning_trace=reasoning_result.reasoning_trace,
                    memory_context=memory_context.conversation_summary,
                    execution_time=time.time() - start_time,
                    metadata={
                        'search_strategy': reasoning_result.search_strategy,
                        'tools_used': reasoning_result.tools_to_use,
                        'results_found': len(orchestration_result.final_results),
                        'memory_confidence': memory_context.memory_confidence,
                        'reasoning_confidence': reasoning_result.confidence
                    }
                )

                # Actualizar memoria
                self.memory.add_turn(query, final_response.answer)

                return final_response

        except Exception as e:
            import logging
            logger = logging.getLogger(__name__)
            logger.error(f"Error processing query: {e}")
            
            # Respuesta de error
            error_response = ConversationResponse(
                answer=f"Lo siento, ocurrió un error procesando tu consulta: {str(e)}",
                confidence_score=0.0,
                confidence_level="baja",
                confidence_emoji="🔴",
                sources=[],
                reasoning_trace=[f"Error: {str(e)}"],
                memory_context="",
                execution_time=time.time() - start_time,
                metadata={'error': str(e)}
            )
            
            return error_response

    def _generate_streaming_response(
        self,
        query: str,
        search_results: List[Dict[str, Any]],
        memory_context: MemoryContext,
        reasoning_result: ReasoningResult,
        processed_sources: List[Dict[str, Any]],
        start_time: float
    ) -> StreamingConversationResponse:
        """Genera respuesta con streaming"""
        
        # Preparar contexto expandido para el LLM
        expanded_results = []
        for result in search_results:
            expanded_result = {
                'text': result.get('text', result.get('content', '')),
                'source': result.get('source_file', result.get('title', result.get('source', 'Fuente desconocida'))),
                'score': result.get('score', 0.0),
                'metadata': result.get('metadata', {})
            }
            expanded_results.append(expanded_result)

        # Crear generador de streaming
        def stream_generator():
            full_text = []
            
            try:
                # Usar el método de streaming del LLM client
                for chunk in self.llm_client.generate_with_citations_streaming(
                    query=query,
                    expanded_results=expanded_results
                ):
                    if chunk['type'] == 'chunk':
                        text = chunk['text']
                        full_text.append(text)
                        yield {
                            'type': 'text',
                            'content': text
                        }
                
                # Al final del streaming, extraer confidence del texto completo
                final_text = ''.join(full_text)
                confidence_data = self._extract_confidence_from_text(final_text)
                
                yield {
                    'type': 'final',
                    'confidence_score': confidence_data['confidence_score'],
                    'confidence_level': confidence_data['confidence_level'],
                    'confidence_emoji': confidence_data['confidence_emoji'],
                    'full_text': final_text
                }
                
                # Actualizar memoria con la respuesta completa
                self.memory.add_conversation_turn(query, final_text)
                        
            except Exception as e:
                yield {
                    'type': 'error',
                    'error': str(e)
                }

        # Crear respuesta de streaming
        streaming_response = StreamingConversationResponse(
            stream_generator=stream_generator(),
            confidence_score=0.0,  # Se actualizará durante el streaming
            confidence_level="media",  # Se actualizará durante el streaming
            confidence_emoji="🟡",  # Se actualizará durante el streaming
            sources=processed_sources,
            reasoning_trace=reasoning_result.reasoning_trace,
            memory_context=memory_context.conversation_summary,
            execution_time=time.time() - start_time,
            metadata={
                'search_strategy': reasoning_result.search_strategy,
                'tools_used': reasoning_result.tools_to_use,
                'results_found': len(search_results),
                'memory_confidence': memory_context.memory_confidence,
                'reasoning_confidence': reasoning_result.confidence,
                'streaming': True
            }
        )

        return streaming_response

    def _extract_confidence_from_text(self, text: str) -> Dict[str, Any]:
        """Extrae información de confianza del texto generado"""
        import re
        
        # PASO 1: Buscar patrones explícitos de confianza (CONFIDENCE: XX%)
        explicit_patterns = [
            r'CONFIDENCE:\s*(\d+)%',
            r'confidence:\s*(\d+)%',
            r'Confianza:\s*(\d+)%',
            r'confianza:\s*(\d+)%',
            r'(\d+)%\s*confidence',
            r'(\d+)%\s*confianza'
        ]
        
        confidence_score = None
        for pattern in explicit_patterns:
            match = re.search(pattern, text, re.IGNORECASE)
            if match:
                confidence_score = float(match.group(1)) / 100.0
                break
        
        # PASO 2: Si no se encuentra patrón explícito, usar análisis heurístico
        if confidence_score is None:
            # Buscar indicadores de alta confianza
            high_confidence_indicators = [
                "según el documento", "claramente establece", "específicamente menciona",
                "detalladamente describe", "explícitamente indica", "documentación específica",
                "evidencias documentales", "información específica", "datos concretos"
            ]
            
            # Buscar indicadores de baja confianza
            low_confidence_indicators = [
                "no tengo información", "no encuentro", "no está claro",
                "podría ser", "posiblemente", "no estoy seguro", "no se menciona",
                "no existe información específica", "conocimiento general", "no se encuentra"
            ]
            
            text_lower = text.lower()
            
            high_count = sum(1 for indicator in high_confidence_indicators if indicator in text_lower)
            low_count = sum(1 for indicator in low_confidence_indicators if indicator in text_lower)
            
            if low_count > 0:
                confidence_score = 0.4
            elif high_count > 0:
                confidence_score = 0.9
            else:
                confidence_score = 0.7
        
        # PASO 3: Determinar nivel y emoji basado en el score
        if confidence_score >= 0.8:
            confidence_level = "alta"
            confidence_emoji = "🟢"
        elif confidence_score >= 0.6:
            confidence_level = "media"
            confidence_emoji = "🟡"
        else:
            confidence_level = "baja"
            confidence_emoji = "🔴"
        
        return {
            'confidence_score': confidence_score,
            'confidence_level': confidence_level,
            'confidence_emoji': confidence_emoji
        }
