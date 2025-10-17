#!/usr/bin/env python3
"""
Multi-Application Conversational RAG Chat Interface
Supports multiple applications with separate indices, S3 buckets, and system prompts
"""

import sys
import argparse
import time
from typing import Dict, Any, List, Generator, Union, Optional
from pathlib import Path

# Add parent directory to path
sys.path.insert(0, str(Path(__file__).parent.parent))

from src.utils.multi_app_config_manager import MultiAppConfigManager
from src.agent.advanced_conversational_agent import AdvancedConversationalAgent, ConversationResponse
from src.agent.advanced_memory import MemoryContext
from src.agent.reasoning_agent_fixed import ReasoningResult
from src.generation.llm_client import LLMClient
from src.utils.connection_manager import ConnectionManager
import tempfile
import os
import yaml


class MultiAppStreamingConversationResponse:
    """Respuesta de conversación con streaming para multi-aplicación"""
    
    def __init__(self, 
                 stream_generator: Generator,
                 confidence_score: float,
                 confidence_level: str,
                 confidence_emoji: str,
                 sources: List[Dict[str, Any]],
                 reasoning_trace: List[str],
                 memory_context: str,
                 execution_time: float,
                 metadata: Dict[str, Any],
                 application_info: Dict[str, str]):
        self.stream_generator = stream_generator
        self.confidence_score = confidence_score
        self.confidence_level = confidence_level
        self.confidence_emoji = confidence_emoji
        self.sources = sources
        self.reasoning_trace = reasoning_trace
        self.memory_context = memory_context
        self.execution_time = execution_time
        self.metadata = metadata
        self.application_info = application_info
        self.answer = ""  # Se llenará con el streaming
    
    def get_stream(self):
        """Obtiene el generador de streaming"""
        return self.stream_generator


class MultiAppConversationalAgent(AdvancedConversationalAgent):
    """Agente conversacional multi-aplicación con soporte para streaming"""
    
    def __init__(self, app_name: Optional[str] = None, 
                 config_path: str = "config/multi_app_config.yaml"):
        """
        Initialize multi-application conversational agent.
        
        Args:
            app_name: Name of the application to use
            config_path: Path to multi-application configuration
        """
        self.config_manager = MultiAppConfigManager(config_path)
        self.app_name = app_name or self.config_manager.default_app
        self.application_info = self.config_manager.get_application_info(self.app_name)
        
        # Validate application
        if not self.config_manager.validate_application(self.app_name):
            available_apps = ', '.join(self.config_manager.get_available_applications())
            raise ValueError(f"Application '{self.app_name}' not found. Available: {available_apps}")
        
        # Create temporary legacy config file for compatibility
        self.legacy_config = self.config_manager.create_legacy_config(self.app_name)
        self.temp_config_file = self._create_temp_config_file()
        
        # Initialize components needed for parent class
        from src.generation.llm_client_fixed import LLMClient
        from src.generation.citation_manager_fixed import FixedCitationManager as CitationManager
        from src.retrieval.specialized_retrievers import RetrieverFactory
        from src.utils.config_loader import ConfigLoader
        
        # Load config using the temporary config file
        config_loader = ConfigLoader()
        config = config_loader.load_config(self.temp_config_file)
        
        # Initialize connection manager
        connection_manager = ConnectionManager(config_path=self.temp_config_file)
        
        # Initialize components with correct parameters
        llm_client = LLMClient(config_path=self.temp_config_file)
        
        # RetrieverFactory is a static class, just pass the class itself
        retriever_factory = RetrieverFactory
        
        citation_manager = CitationManager()
        
        # Initialize parent class with proper components
        super().__init__(
            llm_client=llm_client,
            retriever_factory=retriever_factory,
            citation_manager=citation_manager,
            memory_file=f"data/memory/conversation_memory_{self.app_name}.json",
            config_path=self.temp_config_file
        )
        
        # Override system prompt with application-specific one
        self.system_prompt = self.config_manager.get_system_prompt(self.app_name)
        
        # Override LLM client's system prompt method to use application-specific prompt
        original_get_system_prompt = self.llm_client._get_system_prompt
        self.llm_client._get_system_prompt = lambda custom_prompt=None: custom_prompt or self.system_prompt
        
        print(f"🚀 Multi-App RAG Agent initialized")
        print(f"📱 Application: {self.application_info['name']}")
        print(f"🔍 Index: {self.config_manager.get_opensearch_index_name(self.app_name)}")
        print(f"📦 S3 Bucket: {self.config_manager.get_s3_config(self.app_name)['bucket']}")
        print(f"💬 Custom system prompt loaded")
        print("-" * 60)
    
    def _create_temp_config_file(self) -> str:
        """Create temporary configuration file for legacy compatibility."""
        temp_file = tempfile.NamedTemporaryFile(mode='w', suffix='.yaml', delete=False)
        yaml.dump(self.legacy_config, temp_file, default_flow_style=False)
        temp_file.close()
        return temp_file.name
    
    def __del__(self):
        """Clean up temporary configuration file."""
        if hasattr(self, 'temp_config_file') and os.path.exists(self.temp_config_file):
            os.unlink(self.temp_config_file)
    
    def process_query(
        self,
        query: str,
        stream: bool = False,
        max_results: int = 10
    ) -> Union[ConversationResponse, MultiAppStreamingConversationResponse]:
        """
        Process query with application-specific configuration.
        
        Args:
            query: User query
            stream: Whether to use streaming
            max_results: Maximum number of search results
            
        Returns:
            ConversationResponse or MultiAppStreamingConversationResponse
        """
        start_time = time.time()

        try:
            # Get application-specific RAG config
            rag_config = self.config_manager.get_rag_config(self.app_name)
            max_results = min(max_results, rag_config.get('search', {}).get('max_results', 8))
            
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

            # PASO 5: Manejar respuestas conversacionales
            if orchestration_result.strategy_used == "conversational":
                return self._generate_conversational_response(
                    query=query,
                    memory_context=memory_context,
                    reasoning_result=reasoning_result,
                    start_time=start_time,
                    stream=stream
                )

            # PASO 6: Procesar citas (antes de generar respuesta)
            processed_sources = self.citation_manager.process_sources(
                orchestration_result.final_results
            )

            # PASO 7: Generar respuesta (con o sin streaming)
            if stream:
                return self._generate_streaming_response_multi_app(
                    query=query,
                    search_results=orchestration_result.final_results,
                    memory_context=memory_context,
                    reasoning_result=reasoning_result,
                    processed_sources=processed_sources,
                    start_time=start_time
                )
            else:
                # Modo no-streaming con prompt personalizado
                response_data = self._generate_response_with_confidence_multi_app(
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
                        'reasoning_confidence': reasoning_result.confidence,
                        'application': self.application_info
                    }
                )

                # Actualizar memoria
                self.memory.add_conversation_turn(query, final_response.answer)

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
                metadata={'error': str(e), 'application': self.application_info}
            )
            
            return error_response
    
    def _generate_response_with_confidence_multi_app(
        self,
        query: str,
        search_results: List[Dict[str, Any]],
        memory_context: MemoryContext,
        reasoning_result: ReasoningResult
    ) -> Dict[str, Any]:
        """Generate response with application-specific system prompt."""
        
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

        # Usar el LLM client con prompt personalizado
        llm_response = self.llm_client.generate_with_citations(
            query=query,
            expanded_results=expanded_results
        )

        # Extraer información de confianza
        confidence_score = llm_response.get('confidence_score')
        if confidence_score is None:
            confidence_score = 0.7  # Default value when None
        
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
            'answer': llm_response['answer'],
            'confidence_score': confidence_score,
            'confidence_level': confidence_level,
            'confidence_emoji': confidence_emoji
        }
    
    def _generate_streaming_response_multi_app(
        self,
        query: str,
        search_results: List[Dict[str, Any]],
        memory_context: MemoryContext,
        reasoning_result: ReasoningResult,
        processed_sources: List[Dict[str, Any]],
        start_time: float
    ) -> MultiAppStreamingConversationResponse:
        """Genera respuesta con streaming y información de aplicación"""
        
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
                    'full_text': final_text,
                    'application': self.application_info
                }
                
                # Actualizar memoria con la respuesta completa
                self.memory.add_conversation_turn(query, final_text)
                        
            except Exception as e:
                yield {
                    'type': 'error',
                    'error': str(e)
                }

        # Crear respuesta de streaming
        streaming_response = MultiAppStreamingConversationResponse(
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
            },
            application_info=self.application_info
        )

        return streaming_response
    
    def _generate_conversational_response(
        self,
        query: str,
        memory_context: MemoryContext,
        reasoning_result: ReasoningResult,
        start_time: float,
        stream: bool = False
    ) -> Union[ConversationResponse, MultiAppStreamingConversationResponse]:
        """
        Genera respuesta conversacional sin búsqueda de documentos.
        
        Args:
            query: Consulta del usuario
            memory_context: Contexto de memoria
            reasoning_result: Resultado del razonamiento
            start_time: Tiempo de inicio
            stream: Si usar streaming
            
        Returns:
            Respuesta conversacional
        """
        # Generar respuesta conversacional usando el LLM sin contexto de documentos
        conversational_prompt = f"""Eres un asistente especializado en {self.application_info['name']}.
        
Descripción del sistema: {self.application_info['description']}

El usuario te ha saludado o hecho una pregunta conversacional: "{query}"

Responde de manera amigable y profesional. Si es un saludo, preséntate brevemente y explica cómo puedes ayudar con información sobre {self.application_info['name']}.

No busques en documentos para esta respuesta, simplemente sé conversacional y útil."""

        try:
            # Usar el LLM client para generar respuesta conversacional
            llm_response = self.llm_client.generate(
                query=query,
                context="",
                system_prompt=conversational_prompt,
                max_tokens=300,
                temperature=0.7
            )
            
            answer = llm_response.get('answer', 'Hola! Soy tu asistente especializado. ¿En qué puedo ayudarte?')
            
            # Crear respuesta final
            final_response = ConversationResponse(
                answer=answer,
                confidence_score=0.95,  # Alta confianza para respuestas conversacionales
                confidence_level="alta",
                confidence_emoji="🟢",
                sources=[],  # No hay fuentes para respuestas conversacionales
                reasoning_trace=[reasoning_result.reasoning_trace],
                memory_context=memory_context.conversation_summary,
                execution_time=time.time() - start_time,
                metadata={
                    'search_strategy': 'conversational',
                    'tools_used': [],
                    'results_found': 0,
                    'memory_confidence': memory_context.memory_confidence,
                    'reasoning_confidence': reasoning_result.confidence,
                    'application': self.application_info,
                    'conversational': True
                }
            )
            
            # Actualizar memoria
            self.memory.add_conversation_turn(query, final_response.answer)
            
            return final_response
            
        except Exception as e:
            # Fallback a respuesta simple
            fallback_answer = f"¡Hola! Soy tu asistente especializado en {self.application_info['name']}. ¿En qué puedo ayudarte hoy?"
            
            final_response = ConversationResponse(
                answer=fallback_answer,
                confidence_score=0.9,
                confidence_level="alta",
                confidence_emoji="🟢",
                sources=[],
                reasoning_trace=[f"Conversational fallback: {str(e)}"],
                memory_context=memory_context.conversation_summary,
                execution_time=time.time() - start_time,
                metadata={
                    'search_strategy': 'conversational',
                    'tools_used': [],
                    'results_found': 0,
                    'application': self.application_info,
                    'conversational': True,
                    'fallback': True
                }
            )
            
            self.memory.add_conversation_turn(query, final_response.answer)
            return final_response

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
        # Ensure confidence_score is not None
        if confidence_score is None:
            confidence_score = 0.7  # Default value when None
            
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


def print_application_info(config_manager: MultiAppConfigManager):
    """Print information about available applications."""
    apps_info = config_manager.list_applications_info()
    
    print("\n📱 Available Applications:")
    print("=" * 60)
    for app in apps_info:
        print(f"🔹 ID: {app['id']}")
        print(f"   Name: {app['name']}")
        print(f"   Description: {app['description']}")
        print(f"   Index: {app['index_name']}")
        print(f"   S3 Bucket: {app['s3_bucket']}")
        print(f"   S3 Prefix: {app['s3_prefix']}")
        print("-" * 40)


def main():
    """Main function for multi-application chat interface."""
    parser = argparse.ArgumentParser(
        description="Multi-Application Conversational RAG Chat Interface",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
  python3 multi_app_chat.py --app gadea
  python3 multi_app_chat.py --app pds --stream
  python3 multi_app_chat.py --list-apps
  python3 multi_app_chat.py --app erp_financiero --max-results 10
        """
    )
    
    parser.add_argument(
        '--app', '-a',
        type=str,
        help='Application name to use (e.g., gadea, pds, erp_financiero)'
    )
    
    parser.add_argument(
        '--config', '-c',
        type=str,
        default='config/multi_app_config.yaml',
        help='Path to multi-application configuration file'
    )
    
    parser.add_argument(
        '--stream', '-s',
        action='store_true',
        help='Enable streaming responses'
    )
    
    parser.add_argument(
        '--max-results', '-m',
        type=int,
        default=8,
        help='Maximum number of search results (default: 8)'
    )
    
    parser.add_argument(
        '--list-apps', '-l',
        action='store_true',
        help='List available applications and exit'
    )
    
    parser.add_argument(
        '--validate', '-v',
        type=str,
        help='Validate configuration for specific application'
    )
    
    args = parser.parse_args()
    
    try:
        # Initialize configuration manager
        config_manager = MultiAppConfigManager(args.config)
        
        # Handle list applications
        if args.list_apps:
            print_application_info(config_manager)
            return
        
        # Handle validation
        if args.validate:
            validation_result = config_manager.validate_configuration(args.validate)
            print(f"\n🔍 Validation for application '{args.validate}':")
            print("=" * 50)
            print(f"Valid: {'✅' if validation_result['valid'] else '❌'}")
            
            if validation_result['errors']:
                print("\n❌ Errors:")
                for error in validation_result['errors']:
                    print(f"  - {error}")
            
            if validation_result['warnings']:
                print("\n⚠️  Warnings:")
                for warning in validation_result['warnings']:
                    print(f"  - {warning}")
            
            return
        
        # Initialize agent
        agent = MultiAppConversationalAgent(
            app_name=args.app,
            config_path=args.config
        )
        
        print(f"\n💬 Multi-Application RAG Chat Interface")
        print(f"Type 'quit', 'exit', or 'bye' to end the conversation")
        print(f"Type 'help' for available commands")
        print(f"Streaming: {'Enabled' if args.stream else 'Disabled'}")
        print("=" * 60)
        
        while True:
            try:
                # Get user input
                user_input = input(f"\n[{agent.application_info['name']}] You: ").strip()
                
                if not user_input:
                    continue
                
                # Handle special commands
                if user_input.lower() in ['quit', 'exit', 'bye']:
                    print("\n👋 Goodbye!")
                    break
                
                if user_input.lower() == 'help':
                    print("\n📖 Available commands:")
                    print("  help - Show this help message")
                    print("  quit/exit/bye - End the conversation")
                    print("  switch <app_name> - Switch to different application")
                    print("  info - Show current application information")
                    print("  apps - List available applications")
                    continue
                
                if user_input.lower().startswith('switch '):
                    new_app = user_input[7:].strip()
                    try:
                        agent = MultiAppConversationalAgent(
                            app_name=new_app,
                            config_path=args.config
                        )
                        print(f"✅ Switched to application: {agent.application_info['name']}")
                    except ValueError as e:
                        print(f"❌ Error switching application: {e}")
                    continue
                
                if user_input.lower() == 'info':
                    print(f"\n📱 Current Application Information:")
                    print(f"  Name: {agent.application_info['name']}")
                    print(f"  Description: {agent.application_info['description']}")
                    print(f"  ID: {agent.application_info['app_id']}")
                    continue
                
                if user_input.lower() == 'apps':
                    print_application_info(config_manager)
                    continue
                
                # Process query
                print(f"\n🤔 Processing query...")
                start_time = time.time()
                
                response = agent.process_query(
                    query=user_input,
                    stream=args.stream,
                    max_results=args.max_results
                )
                
                if args.stream and hasattr(response, 'get_stream'):
                    # Handle streaming response
                    print(f"\n🤖 Assistant: ", end='', flush=True)
                    
                    for chunk in response.get_stream():
                        if chunk['type'] == 'text':
                            print(chunk['content'], end='', flush=True)
                        elif chunk['type'] == 'final':
                            print(f"\n\n{chunk['confidence_emoji']} Confidence: {chunk['confidence_score']*100:.0f}% ({chunk['confidence_level']})")
                            print(f"⏱️  Time: {response.execution_time:.2f}s")
                            if response.sources:
                                print(f"📚 Sources: {len(response.sources)} documents")
                        elif chunk['type'] == 'error':
                            print(f"\n❌ Error: {chunk['error']}")
                            break
                else:
                    # Handle regular response
                    print(f"\n🤖 Assistant: {response.answer}")
                    print(f"\n{response.confidence_emoji} Confidence: {response.confidence_score*100:.0f}% ({response.confidence_level})")
                    print(f"⏱️  Time: {response.execution_time:.2f}s")
                    if response.sources:
                        print(f"📚 Sources: {len(response.sources)} documents")
                
            except KeyboardInterrupt:
                print("\n\n👋 Goodbye!")
                break
            except Exception as e:
                print(f"\n❌ Error: {e}")
                continue
    
    except Exception as e:
        print(f"❌ Fatal error: {e}")
        sys.exit(1)


if __name__ == "__main__":
    main()
