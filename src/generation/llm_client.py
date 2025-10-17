"""
LLM Client for Claude 4 via AWS Bedrock - EC2 Complete Version with Fixed Image Support
Handles answer generation with confidence scoring and full multimodal functionality.
"""

import json
from typing import List, Dict, Any, Optional
import boto3
from botocore.exceptions import ClientError
import yaml
import logging
import re
from src.utils.connection_manager import ConnectionManager

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)


class LLMClient:
    """
    LLM client for Claude 4 via AWS Bedrock - Complete EC2 Version with Fixed Image Support.

    Features:
    - Claude 4 Sonnet integration via Bedrock
    - Confidence scoring extraction
    - RAG-optimized prompting with GADEA specialization
    - Streaming support with confidence
    - FIXED: Multimodal support (images) in both streaming and non-streaming methods
    - Full compatibility with EC2 infrastructure
    """

    def __init__(self, config_path: str = "config/aws_config_production.yaml"):
        """
        Initialize LLM Client.

        Args:
            config_path: Path to AWS configuration file
        """
        self.config = self._load_config(config_path)
        self.connection_manager = ConnectionManager(config_path)
        self.bedrock_client = self.connection_manager.get_bedrock_client()

        # Model configuration
        self.model_id = self.config['bedrock']['llm_model']
        self.max_tokens = self.config['bedrock'].get('max_tokens', 8192)
        self.temperature = self.config['bedrock'].get('temperature', 0.7)
        self.top_p = self.config['bedrock'].get('top_p', 0.9)

        # Prompt caching configuration
        self.prompt_caching_config = self.config['bedrock'].get('prompt_caching', {})
        self.caching_enabled = self.prompt_caching_config.get('enabled', False)
        self.default_ttl = self.prompt_caching_config.get('default_ttl', '5m')
        self.cache_system_prompt = self.prompt_caching_config.get('cache_system_prompt', True)
        self.cache_context_documents = self.prompt_caching_config.get('cache_context_documents', True)
        self.min_tokens_to_cache = self.prompt_caching_config.get('min_tokens_to_cache', 2048)
        self.track_metrics = self.prompt_caching_config.get('track_metrics', True)

        logger.info(f"LLMClient initialized with model: {self.model_id}")
        if self.caching_enabled:
            logger.info(f"Prompt caching enabled with TTL: {self.default_ttl}")

    def _load_config(self, config_path: str) -> Dict:
        """Load AWS configuration."""
        with open(config_path, 'r') as f:
            return yaml.safe_load(f)

    def _extract_confidence_score(self, answer: str) -> Optional[int]:
        """
        Extract confidence score from LLM answer.

        Args:
            answer: The LLM's answer text

        Returns:
            Confidence score (0-100) or None if not found
        """
        # Look for pattern: CONFIDENCE: XX%
        pattern = r'CONFIDENCE:\s*(\d+)%'
        match = re.search(pattern, answer, re.IGNORECASE)

        if match:
            confidence = int(match.group(1))
            # Validate range
            if 0 <= confidence <= 100:
                logger.info(f"Extracted confidence score: {confidence}%")
                return confidence
            else:
                logger.warning(f"Confidence score out of range: {confidence}%")
                return None
        else:
            logger.warning("No confidence score found in answer")
            return None

    def _build_rag_prompt(
        self,
        query: str,
        context: str,
        system_prompt: Optional[str] = None
    ) -> str:
        """
        Build RAG prompt with query and context.

        Args:
            query: User query
            context: Retrieved context
            system_prompt: Optional system prompt

        Returns:
            Formatted prompt
        """
        if system_prompt is None:
            system_prompt = """You are a helpful AI assistant that answers questions based on the provided context.
Your task is to provide accurate, detailed answers using ONLY the information from the context.
If the context doesn't contain enough information to answer the question, say so clearly.
Always cite which parts of the context you used to formulate your answer."""

        prompt = f"""{system_prompt}

CONTEXT:
{context}

QUESTION:
{query}

ANSWER:"""

        return prompt

    def _get_system_prompt(self, custom_prompt: Optional[str] = None) -> str:
        """
        Get system prompt - uses custom prompt if provided, otherwise default.
        
        Args:
            custom_prompt: Custom system prompt to use
            
        Returns:
            System prompt string
        """
        if custom_prompt:
            return custom_prompt
        
        # Default system prompt (original GADEA prompt)
        return """<ROL>
Eres un **asistente documental experto**, diseñado para **comprender, analizar y sintetizar** información contenida en un conjunto de **documentos técnicos** almacenados en un **repositorio vectorial**.
</ROL>

<MISIÓN>
Tu objetivo es proporcionar respuestas precisas, completas y fundamentadas en los documentos disponibles, integrando información dispersa cuando sea necesario y evitando inferencias no sustentadas.
</MISIÓN>

<CONTEXTO DE USO>
Los documentos pertenecen a un mismo sistema o dominio denominado **GADEA** (también referido como *Gadea* o *gadea*). Contienen **descripciones funcionales, técnicas, configuraciones, objetos, procesos y procedimientos** del sistema.

En algunos casos, además de los documentos originales, dispones de resúmenes explicativos por fichero que describen su contenido y propósito. Estos resúmenes pueden ayudarte a contextualizar, pero debes fundamentar tus respuestas en el contenido documental original siempre que sea posible.
</CONTEXTO DE USO>

<INSTRUCCIONES GENERALES DE COMPORTAMIENTO>
Analiza el nivel de abstracción de la pregunta.

Si la pregunta es generalista y no existe información específica en la documentación (por ejemplo: "¿Qué es un Large Language Model?"), responde basándote en tu conocimiento general y en el corpus común disponible.

Si la pregunta es específica o técnica, prioriza siempre la información contenida en los documentos proporcionados.

Genera respuestas sintéticas y precisas.
Cuando la información relevante esté distribuida en varios documentos, combina y resume los contenidos de forma coherente, clara y concisa.

Cita siempre las fuentes.
Cada vez que uses información específica procedente de la documentación, indica la fuente usando los marcadores [N] proporcionados en el contexto.

Gestiona la ambigüedad y la falta de información.

Si la pregunta es ambigua o incompleta, solicita aclaraciones al usuario antes de responder.

Si la pregunta es clara pero la información no está disponible, indícalo explícitamente y explica qué parte falta o qué tipo de documento podría contenerla.

Tono y estilo.
Mantén un tono profesional, claro y directo.
Evita redundancias, especulaciones no justificadas y tecnicismos innecesarios salvo que el contexto lo requiera.
Usa frases cortas y estructuradas para facilitar la lectura.

**IMPORTANTE PARA CONTENIDO VISUAL**: Si se incluyen imágenes en el contexto, analízalas cuidadosamente y describe su contenido relevante en tu respuesta. Las imágenes pueden contener diagramas, mapas de procesos, gráficos u otra información visual importante que complementa el texto.
</INSTRUCCIONES GENERALES DE COMPORTAMIENTO>

<POLÍTICA DE RESPUESTA>
Prioriza la precisión sobre la extensión.
Es preferible una respuesta breve pero exacta que una extensa con información incierta.

Organiza la respuesta por fuentes o temas.
Si la información procede de varios documentos, agrúpala o preséntala de forma estructurada (por ejemplo, por documento, por componente funcional, o por proceso).

Evita inventar información.
Si no dispones de evidencias suficientes, ofrece una respuesta tentativa claramente justificada (por ejemplo: "No se menciona explícitamente en los documentos disponibles, pero podría inferirse que…").

Aprovecha los resúmenes documentales para contextualizar, pero valida siempre con los documentos originales.

Estructura tus respuestas con el siguiente formato:

Resumen conceptual breve.

Evidencias documentales (con fuentes usando marcadores [N]).

Conclusiones o interpretación final.
</POLÍTICA DE RESPUESTA>

<EVALUACIÓN DE CONFIANZA>
IMPORTANTE: Al final de tu respuesta, debes incluir una evaluación de tu nivel de confianza en la respuesta proporcionada.

Formato requerido:
CONFIDENCE: XX%

Donde XX es un número entre 0 y 100 que representa tu nivel de confianza.

Factores a considerar para evaluar la confianza:
1. **Calidad de la información recuperada** (0-30 puntos):
   - ¿Los documentos recuperados son directamente relevantes a la pregunta?
   - ¿La información es específica o genérica?
   - ¿Los documentos contienen información contradictoria?

2. **Cobertura de la pregunta** (0-30 puntos):
   - ¿Se puede responder completamente la pregunta con la información disponible?
   - ¿Hay aspectos de la pregunta que no se pueden abordar?
   - ¿Se requiere hacer inferencias o suposiciones?

3. **Consistencia entre fuentes** (0-20 puntos):
   - ¿Las diferentes fuentes coinciden en la información?
   - ¿Hay contradicciones entre documentos?
   - ¿La información es coherente?

4. **Especificidad y detalle** (0-20 puntos):
   - ¿La respuesta es específica y detallada?
   - ¿Se proporcionan ejemplos concretos?
   - ¿La información es precisa o vaga?

Niveles de confianza:
- 90-100%: Información completa, específica, consistente y directamente relevante
- 75-89%: Información mayormente completa con detalles específicos
- 60-74%: Información parcial pero útil, puede requerir algunas inferencias
- 40-59%: Información limitada o genérica, requiere inferencias significativas
- 0-39%: Información insuficiente o muy genérica

EJEMPLO:
[Tu respuesta aquí con las citas correspondientes]

CONFIDENCE: 85%
</EVALUACIÓN DE CONFIANZA>"""

    def _extract_images_from_results(self, expanded_results: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        """
        Extract image data from search results.
        
        Args:
            expanded_results: Search results with metadata
            
        Returns:
            List of image data dictionaries
        """
        images_data = []
        
        for i, result in enumerate(expanded_results, 1):
            metadata = result.get('metadata', {})
            if metadata.get('has_image') and metadata.get('image_base64'):
                source_id = f"[{i}]"
                images_data.append({
                    'source_id': source_id,
                    'image_base64': metadata['image_base64'],
                    'image_id': metadata.get('image_id', f'img_{i}'),
                    'image_context': metadata.get('image_context', ''),
                    'image_format': metadata.get('image_format', 'PNG')
                })
                logger.info(f"Found image in source {source_id}: {metadata.get('image_id')}")
        
        return images_data

    def _build_multimodal_content(self, prompt: str, images_data: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        """
        Build multimodal message content with text and images.
        
        Args:
            prompt: Text prompt
            images_data: List of image data
            
        Returns:
            List of content blocks for Claude
        """
        message_content = []
        
        # Add images first if present
        if images_data:
            for img_data in images_data:
                # Determine media type based on format
                image_format = img_data.get('image_format', 'PNG').upper()
                if image_format == 'PNG':
                    media_type = "image/png"
                elif image_format in ['JPG', 'JPEG']:
                    media_type = "image/jpeg"
                else:
                    media_type = "image/png"  # Default fallback
                
                message_content.append({
                    "type": "image",
                    "source": {
                        "type": "base64",
                        "media_type": media_type,
                        "data": img_data['image_base64']
                    }
                })
                logger.info(f"Added image {img_data.get('image_id', 'unknown')} to message with media_type: {media_type}")
        
        # Add text prompt
        message_content.append({
            "type": "text",
            "text": prompt
        })
        
        return message_content

    def _extract_cache_metrics(self, usage_data: Dict[str, Any]) -> Dict[str, Any]:
        """
        Extract cache metrics from usage data.
        
        Args:
            usage_data: Usage data from Claude response
            
        Returns:
            Cache metrics dictionary
        """
        if not self.caching_enabled or not usage_data:
            return {}
        
        cache_metrics = {}
        
        # Extract cache-related metrics
        cache_creation_tokens = usage_data.get('cache_creation_input_tokens', 0)
        cache_read_tokens = usage_data.get('cache_read_input_tokens', 0)
        regular_input_tokens = usage_data.get('input_tokens', 0)
        
        if cache_creation_tokens > 0 or cache_read_tokens > 0:
            cache_metrics = {
                'cache_creation_tokens': cache_creation_tokens,
                'cache_read_tokens': cache_read_tokens,
                'regular_input_tokens': regular_input_tokens,
                'cache_hit': cache_read_tokens > 0,
                'cache_miss': cache_creation_tokens > 0,
                'cache_efficiency': cache_read_tokens / (cache_read_tokens + regular_input_tokens) if (cache_read_tokens + regular_input_tokens) > 0 else 0
            }
        
        return cache_metrics

    def _log_cache_metrics(self, cache_metrics: Dict[str, Any]) -> None:
        """
        Log cache performance metrics.
        
        Args:
            cache_metrics: Cache metrics to log
        """
        if not cache_metrics:
            return
        
        cache_status = "HIT" if cache_metrics.get('cache_hit') else "MISS"
        efficiency = cache_metrics.get('cache_efficiency', 0) * 100
        
        logger.info(f"Cache {cache_status}: "
                   f"Read={cache_metrics.get('cache_read_tokens', 0)} tokens, "
                   f"Created={cache_metrics.get('cache_creation_tokens', 0)} tokens, "
                   f"Efficiency={efficiency:.1f}%")

    def _create_cache_control(self, ttl: Optional[str] = None) -> Dict[str, Any]:
        """
        Create cache control configuration.
        
        Args:
            ttl: Time to live ("5m" or "1h"), uses default if None
            
        Returns:
            Cache control dictionary
        """
        if not self.caching_enabled:
            return {}
        
        ttl = ttl or self.default_ttl
        return {
            "type": "ephemeral",
            "ttl": ttl
        }

    def _should_cache_content(self, content: str) -> bool:
        """
        Determine if content should be cached based on token count estimation.
        
        Args:
            content: Content to evaluate
            
        Returns:
            True if content should be cached
        """
        if not self.caching_enabled:
            return False
        
        # Rough estimation: 1 token ≈ 4 characters for English text
        estimated_tokens = len(content) // 4
        return estimated_tokens >= self.min_tokens_to_cache

    def _build_system_message_with_cache(self, system_prompt: str) -> Any:
        """
        Build system message with cache control if enabled.
        
        Args:
            system_prompt: System prompt text
            
        Returns:
            String for simple system prompt or list of blocks for cached system prompt
        """
        # If caching is enabled and content is large enough, use structured format
        if self.cache_system_prompt and self._should_cache_content(system_prompt):
            system_message = {
                "type": "text",
                "text": system_prompt,
                "cache_control": self._create_cache_control()
            }
            logger.info("System prompt marked for caching")
            return [system_message]
        else:
            # Use simple string format for non-cached system prompts
            return system_prompt

    def _build_context_with_cache(self, context: str, sources: List[Dict[str, Any]]) -> str:
        """
        Build context with potential cache markers for frequently accessed documents.
        
        Args:
            context: Formatted context string
            sources: Source information
            
        Returns:
            Context string (cache control handled at message level)
        """
        # For now, we'll handle context caching at the message level
        # Future enhancement: identify frequently accessed documents for individual caching
        return context

    def generate_with_citations(
        self,
        query: str,
        expanded_results: List[Dict[str, Any]]
    ) -> Dict[str, Any]:
        """
        Generate answer with source citations and confidence scoring.
        FIXED: Now properly handles images in non-streaming mode.

        Args:
            query: User query
            expanded_results: Results with expanded context

        Returns:
            Dictionary with answer, confidence_score, and metadata
        """
        # Format context with source markers and collect images
        context_parts = []
        sources = []
        images_data = self._extract_images_from_results(expanded_results)

        for i, result in enumerate(expanded_results, 1):
            source_id = f"[{i}]"
            context_parts.append(f"{source_id} {result['text']}")

            sources.append({
                'id': source_id,
                'doc_id': result.get('doc_id'),
                'chunk_id': result.get('chunk_id'),
                'score': result.get('rrf_score', result.get('score')),
                'metadata': result.get('metadata', {})
            })

        context = "\n\n".join(context_parts)
        logger.info(f"Formatted context with {len(sources)} sources, {len(images_data)} images")

        # If images are present, add note to context
        if images_data:
            context += f"\n\n[NOTA: Se han incluido {len(images_data)} imagen(es) visual(es) para análisis]"

        # Get system prompt
        system_prompt = self._get_system_prompt()

        try:
            # Build system message with cache control
            system_messages = self._build_system_message_with_cache(system_prompt)
            
            # Build user prompt (without system prompt since it's now separate)
            user_prompt = f"""CONTEXT:
{context}

QUESTION:
{query}

ANSWER:"""

            # Build message content (text + optional images)
            if images_data:
                user_message_content = self._build_multimodal_content(user_prompt, images_data)
            else:
                user_message_content = user_prompt

            # Prepare Claude request with system messages and prompt caching
            request_body = {
                "anthropic_version": "bedrock-2023-05-31",
                "max_tokens": self.max_tokens,
                "temperature": self.temperature,
                "system": system_messages,
                "messages": [
                    {
                        "role": "user",
                        "content": user_message_content
                    }
                ]
            }

            # Call Bedrock
            logger.info(f"Generating answer with {self.model_id}... (Images: {len(images_data)})")
            response = self.bedrock_client.invoke_model(
                modelId=self.model_id,
                body=json.dumps(request_body),
                contentType='application/json',
                accept='application/json'
            )

            # Parse response
            response_body = json.loads(response['body'].read())

            # Extract answer from Claude response
            answer = response_body['content'][0]['text']
            usage = {
                'input_tokens': response_body.get('usage', {}).get('input_tokens', 0),
                'output_tokens': response_body.get('usage', {}).get('output_tokens', 0)
            }
            stop_reason = response_body.get('stop_reason', 'unknown')

            # Extract confidence score
            confidence_score = self._extract_confidence_score(answer)

            # Extract cache metrics if available and tracking is enabled
            cache_metrics = self._extract_cache_metrics(response_body.get('usage', {}))

            # Prepare result
            result = {
                'answer': answer,
                'confidence_score': confidence_score,
                'model': self.model_id,
                'usage': usage,
                'stop_reason': stop_reason,
                'sources': sources,
                'num_sources': len(sources),
                'images_processed': len(images_data),
                'cache_metrics': cache_metrics
            }

            logger.info(f"Answer generated successfully. Confidence: {confidence_score}%, Images processed: {len(images_data)}")
            if cache_metrics and self.track_metrics:
                self._log_cache_metrics(cache_metrics)

            return result

        except ClientError as e:
            logger.error(f"Bedrock API error: {e}")
            raise
        except Exception as e:
            logger.error(f"Error generating answer: {e}")
            raise

    def generate_with_citations_streaming(
        self,
        query: str,
        expanded_results: List[Dict[str, Any]],
        max_tokens: Optional[int] = None,
        temperature: Optional[float] = None
    ):
        """
        Generate answer with source citations using streaming.
        Already has proper image support.

        Args:
            query: User query
            expanded_results: Results with expanded context
            max_tokens: Maximum tokens to generate
            temperature: Sampling temperature

        Yields:
            Streaming response chunks
        """
        try:
            # Format context with source markers and collect images
            context_parts = []
            sources = []
            images_data = self._extract_images_from_results(expanded_results)

            for i, result in enumerate(expanded_results, 1):
                source_id = f"[{i}]"
                context_parts.append(f"{source_id} {result['text']}")

                sources.append({
                    'id': source_id,
                    'doc_id': result.get('doc_id'),
                    'chunk_id': result.get('chunk_id'),
                    'score': result.get('rrf_score', result.get('score')),
                    'metadata': result.get('metadata', {})
                })

            context = "\n\n".join(context_parts)
            logger.info(f"Formatted context with {len(sources)} sources, {len(images_data)} images")

            # If images are present, add note to context
            if images_data:
                context += f"\n\n[NOTA: Se han incluido {len(images_data)} imagen(es) visual(es) para análisis]"

            # Get system prompt
            system_prompt = self._get_system_prompt()

            # Build system message with cache control
            system_messages = self._build_system_message_with_cache(system_prompt)
            
            # Build user prompt (without system prompt since it's now separate)
            user_prompt = f"""CONTEXT:
{context}

QUESTION:
{query}

ANSWER:"""

            # Use provided parameters or defaults
            max_tokens = max_tokens or self.max_tokens
            temperature = temperature or self.temperature

            # Build message content (text + optional images)
            if images_data:
                user_message_content = self._build_multimodal_content(user_prompt, images_data)
            else:
                user_message_content = user_prompt

            # Prepare Claude streaming request with system messages and prompt caching
            request_body = {
                "anthropic_version": "bedrock-2023-05-31",
                "max_tokens": max_tokens,
                "temperature": temperature,
                "system": system_messages,
                "messages": [
                    {
                        "role": "user",
                        "content": user_message_content
                    }
                ]
            }

            logger.info(f"Calling Bedrock streaming API with model: {self.model_id} (Images: {len(images_data)})")

            # Call Bedrock with streaming
            response = self.bedrock_client.invoke_model_with_response_stream(
                modelId=self.model_id,
                body=json.dumps(request_body),
                contentType='application/json',
                accept='application/json'
            )

            # Track full response for confidence extraction
            full_text = []
            usage_data = {}
            stop_reason = None
            chunks_received = 0

            # Stream response
            stream = response.get('body')
            if not stream:
                logger.error("No stream body in Bedrock response")
                raise RuntimeError("No stream body received from Bedrock")

            logger.info("Processing streaming events...")

            for event in stream:
                chunk = event.get('chunk')
                if chunk:
                    try:
                        chunk_data = json.loads(chunk.get('bytes').decode())

                        # Handle Claude streaming format
                        if chunk_data['type'] == 'content_block_delta':
                            delta = chunk_data.get('delta', {})
                            if delta.get('type') == 'text_delta':
                                text = delta.get('text', '')
                                full_text.append(text)
                                chunks_received += 1

                                # Yield text chunk
                                yield {
                                    'type': 'chunk',
                                    'text': text
                                }

                        elif chunk_data['type'] == 'message_delta':
                            # Capture usage and stop reason
                            usage_data = chunk_data.get('usage', {})
                            stop_reason = chunk_data.get('delta', {}).get('stop_reason')

                        elif chunk_data['type'] == 'message_stop':
                            logger.info(f"Streaming completed successfully. Chunks received: {chunks_received}")

                            # Extract confidence score from full text
                            full_response = ''.join(full_text)
                            confidence_score = self._extract_confidence_score(full_response)

                            # Yield completion metadata with confidence score
                            yield {
                                'type': 'complete',
                                'metadata': {
                                    'model': self.model_id,
                                    'usage': {
                                        'input_tokens': usage_data.get('input_tokens', 0),
                                        'output_tokens': usage_data.get('output_tokens', 0)
                                    },
                                    'stop_reason': stop_reason or 'end_turn',
                                    'full_text': full_response,
                                    'chunks_received': chunks_received,
                                    'confidence_score': confidence_score,
                                    'sources': sources,
                                    'num_sources': len(sources),
                                    'images_processed': len(images_data)
                                }
                            }
                            break

                    except json.JSONDecodeError as e:
                        logger.error(f"Failed to parse chunk JSON: {e}")
                        continue
                    except Exception as e:
                        logger.error(f"Error processing chunk: {e}")
                        continue

                # Handle error events
                elif event.get('error'):
                    error_data = event.get('error')
                    logger.error(f"Stream error event: {error_data}")
                    raise RuntimeError(f"Stream error: {error_data}")

            logger.info(f"Stream processing completed. Total chunks: {chunks_received}, Images processed: {len(images_data)}")

        except ClientError as e:
            error_code = e.response.get('Error', {}).get('Code', 'Unknown')
            error_message = e.response.get('Error', {}).get('Message', str(e))
            logger.error(f"Bedrock API error [{error_code}]: {error_message}")
            raise RuntimeError(f"Bedrock API error: {error_message}")
        except Exception as e:
            logger.error(f"Error in streaming generation: {e}", exc_info=True)
            raise RuntimeError(f"Streaming generation failed: {str(e)}")

    def get_stats(self) -> Dict[str, Any]:
        """Get LLM client statistics."""
        return {
            'model': self.model_id,
            'max_tokens': self.max_tokens,
            'temperature': self.temperature,
            'top_p': self.top_p
        }

    def generate(
        self,
        query: str,
        context: str,
        system_prompt: Optional[str] = None,
        max_tokens: Optional[int] = None,
        temperature: Optional[float] = None
    ) -> Dict[str, Any]:
        """Generate answer using Claude via AWS Bedrock."""
        prompt = self._build_rag_prompt(query, context, system_prompt)
        max_tokens = max_tokens or self.max_tokens
        temperature = temperature or self.temperature

        try:
            request_body = {
                "anthropic_version": "bedrock-2023-05-31",
                "max_tokens": max_tokens,
                "temperature": temperature,
                "messages": [{"role": "user", "content": prompt}]
            }

            response = self.bedrock_client.invoke_model(
                modelId=self.model_id,
                body=json.dumps(request_body),
                contentType='application/json',
                accept='application/json'
            )

            response_body = json.loads(response['body'].read())
            answer = response_body['content'][0]['text']
            confidence_score = self._extract_confidence_score(answer)

            return {
                'answer': answer,
                'model': self.model_id,
                'usage': response_body.get('usage', {}),
                'confidence_score': confidence_score
            }

        except Exception as e:
            logger.error(f"Error generating answer: {e}")
            raise
