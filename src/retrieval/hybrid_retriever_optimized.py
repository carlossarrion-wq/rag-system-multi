"""
Optimized Hybrid Retriever - Fixed version with better OpenSearch compatibility
"""

import sys
import os
sys.path.append(os.path.join(os.path.dirname(__file__), '..'))

from indexing.opensearch_indexer import OpenSearchIndexer
from utils.connection_manager import ConnectionManager
import json
from typing import List, Dict, Any
from loguru import logger

class HybridRetrieverOptimized:
    def __init__(self, config_path: str = "config/aws_config_production.yaml"):
        self.config_path = config_path
        self.connection_manager = ConnectionManager(config_path)
        self.opensearch_client = self.connection_manager.get_opensearch_client()
        self.bedrock_client = self.connection_manager.get_bedrock_client()

        # Load config
        import yaml
        with open(config_path, 'r') as f:
            self.config = yaml.safe_load(f)

        self.index_name = self.config['services']['opensearch']['index_name']
        self.embedding_model = self.config['bedrock']['embedding_model']

    def _get_embedding(self, text: str) -> List[float]:
        """Generate embedding for text using Bedrock"""
        try:
            body = json.dumps({
                'inputText': text,
                'embeddingConfig': {'outputEmbeddingLength': 1024}
            })

            response = self.bedrock_client.invoke_model(
                modelId=self.embedding_model,
                body=body,
                contentType='application/json',
                accept='application/json'
            )

            response_body = json.loads(response['body'].read())
            return response_body['embedding']

        except Exception as e:
            logger.error(f"Error generating embedding: {e}")
            raise

    def search(self, query: str, top_k: int = 5) -> List[Dict[str, Any]]:
        """
        Perform hybrid search with optimized OpenSearch queries
        """
        try:
            # Generate query embedding
            query_embedding = self._get_embedding(query)

            # Use more compatible vector search with dot product
            vector_search_body = {
                "size": top_k,
                "query": {
                    "script_score": {
                        "query": {"match_all": {}},
                        "script": {
                            "source": """
                                double score = 0.0;
                                for (int i = 0; i < params.query_vector.length; i++) {
                                    score += params.query_vector[i] * doc['embedding'][i];
                                }
                                return score + 1.0;
                            """,
                            "params": {"query_vector": query_embedding}
                        }
                    }
                },
                "_source": ["content", "title", "file_name", "chunk_id", "metadata", 
                           "image_base64", "document_type", "has_images"]
            }

            # Try vector search first
            try:
                vector_response = self.opensearch_client.search(
                    index=self.index_name,
                    body=vector_search_body
                )
                vector_hits = vector_response['hits']['hits']
            except Exception as e:
                logger.warning(f"Vector search failed, using text search only: {e}")
                vector_hits = []

            # Text search
            text_search_body = {
                "size": top_k,
                "query": {
                    "multi_match": {
                        "query": query,
                        "fields": ["content^2", "title", "file_name"],
                        "type": "best_fields"
                    }
                },
                "_source": ["content", "title", "file_name", "chunk_id", "metadata", 
                           "image_base64", "document_type", "has_images"]
            }

            text_response = self.opensearch_client.search(
                index=self.index_name,
                body=text_search_body
            )
            text_hits = text_response['hits']['hits']

            # Combine results using RRF if we have vector results, otherwise use text only
            if vector_hits:
                results = self._combine_results_rrf(vector_hits, text_hits, top_k)
            else:
                results = self._process_hits(text_hits, 'text_only')

            logger.info(f"Hybrid search returned {len(results)} results")
            
            # Log image results for debugging
            image_results = [r for r in results if r['metadata'].get('has_image')]
            if image_results:
                logger.info(f"Found {len(image_results)} results with image data for LLM processing")
            
            return results

        except Exception as e:
            logger.error(f"Error in hybrid search: {e}")
            # Fallback to simple text search
            return self._fallback_text_search(query, top_k)

    def _process_hits(self, hits: List, method: str) -> List[Dict[str, Any]]:
        """Process search hits into standardized format"""
        results = []
        for hit in hits:
            source = hit['_source']
            
            # Get base metadata
            metadata = source.get('metadata', {})
            
            # Add image data to metadata if available
            if source.get('image_base64'):
                metadata['has_image'] = True
                metadata['image_base64'] = source['image_base64']
                metadata['image_id'] = source.get('chunk_id', 'unknown')
                metadata['image_context'] = f"Visual content from {source.get('file_name', 'unknown file')}"
                logger.info(f"Including image data for {source.get('file_name', 'unknown')} in search results")
            else:
                metadata['has_image'] = False

            result = {
                'chunk_id': source.get('chunk_id', ''),
                'text': source.get('content', ''),
                'metadata': metadata,
                'score': float(hit['_score']),
                'retrieval_method': method,
                'source_file': source.get('file_name', ''),
                'title': source.get('title', ''),
                'doc_id': hit['_id']
            }
            results.append(result)
        
        return results

    def _combine_results_rrf(self, vector_hits: List, text_hits: List, top_k: int, k: int = 60) -> List[Dict[str, Any]]:
        """
        Combine vector and text search results using Reciprocal Rank Fusion (RRF)
        """
        # Create score maps
        vector_scores = {}
        text_scores = {}
        all_docs = {}

        # Process vector results
        for rank, hit in enumerate(vector_hits):
            doc_id = hit['_id']
            vector_scores[doc_id] = 1.0 / (k + rank + 1)
            all_docs[doc_id] = hit

        # Process text results
        for rank, hit in enumerate(text_hits):
            doc_id = hit['_id']
            text_scores[doc_id] = 1.0 / (k + rank + 1)
            if doc_id not in all_docs:
                all_docs[doc_id] = hit

        # Calculate RRF scores
        rrf_scores = {}
        for doc_id in all_docs:
            rrf_scores[doc_id] = vector_scores.get(doc_id, 0) + text_scores.get(doc_id, 0)

        # Sort by RRF score and take top_k
        sorted_docs = sorted(rrf_scores.items(), key=lambda x: x[1], reverse=True)[:top_k]

        # Build final results
        results = []
        for doc_id, rrf_score in sorted_docs:
            hit = all_docs[doc_id]
            source = hit['_source']
            
            # Get base metadata
            metadata = source.get('metadata', {})
            
            # Add image data to metadata if available
            if source.get('image_base64'):
                metadata['has_image'] = True
                metadata['image_base64'] = source['image_base64']
                metadata['image_id'] = source.get('chunk_id', 'unknown')
                metadata['image_context'] = f"Visual content from {source.get('file_name', 'unknown file')}"
                logger.info(f"Including image data for {source.get('file_name', 'unknown')} in search results")
            else:
                metadata['has_image'] = False

            result = {
                'chunk_id': source.get('chunk_id', ''),
                'text': source.get('content', ''),
                'metadata': metadata,
                'score': float(hit['_score']),
                'rrf_score': float(rrf_score),
                'retrieval_method': 'hybrid_rrf',
                'source_file': source.get('file_name', ''),
                'title': source.get('title', ''),
                'doc_id': doc_id
            }
            results.append(result)

        return results

    def _fallback_text_search(self, query: str, top_k: int) -> List[Dict[str, Any]]:
        """Fallback to simple text search if hybrid fails"""
        search_body = {
            "size": top_k,
            "query": {
                "multi_match": {
                    "query": query,
                    "fields": ["content^2", "title", "file_name"],
                    "type": "best_fields"
                }
            },
            "_source": ["content", "title", "file_name", "chunk_id", "metadata", 
                       "image_base64", "document_type", "has_images"]
        }

        response = self.opensearch_client.search(
            index=self.index_name,
            body=search_body
        )

        return self._process_hits(response['hits']['hits'], 'text_fallback')
