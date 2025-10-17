"""
Hybrid Retriever for AWS OpenSearch - Fixed version with image support
Combines vector and lexical search using OpenSearch and passes image data to LLM
"""

import sys
import os

# Add the parent directory (src) to the path
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from src.indexing.opensearch_indexer import OpenSearchIndexer
from src.utils.connection_manager import ConnectionManager
import json
from typing import List, Dict, Any
from loguru import logger

class HybridRetriever:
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
        Perform hybrid search combining vector and text search
        FIXED: Now includes image data for LLM processing
        """
        try:
            # Generate query embedding
            query_embedding = self._get_embedding(query)

            # Hybrid search query combining kNN and text search
            search_body = {
                "size": top_k,
                "query": {
                    "bool": {
                        "should": [
                            # Vector similarity search
                            {
                                "knn": {
                                    "embedding": {
                                        "vector": query_embedding,
                                        "k": top_k
                                    }
                                }
                            },
                            # Text search
                            {
                                "multi_match": {
                                    "query": query,
                                    "fields": ["content^2", "title", "file_name"],
                                    "type": "best_fields",
                                    "boost": 0.5
                                }
                            }
                        ],
                        "minimum_should_match": 1
                    }
                },
                # FIXED: Include image_base64 in source fields
                "_source": ["content", "title", "file_name", "chunk_id", "metadata", 
                           "image_base64", "document_type", "has_images"]
            }

            # Execute search
            response = self.opensearch_client.search(
                index=self.index_name,
                body=search_body
            )

            # Process results
            results = []
            for hit in response['hits']['hits']:
                source = hit['_source']
                
                # Get base metadata
                metadata = source.get('metadata', {})
                
                # FIXED: Add image data to metadata if available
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
                    'metadata': metadata,  # Now includes image data when available
                    'score': float(hit['_score']),
                    'retrieval_method': 'hybrid',
                    'source_file': source.get('file_name', ''),
                    'title': source.get('title', '')
                }
                results.append(result)

            logger.info(f"Hybrid search returned {len(results)} results")
            
            # Log image results for debugging
            image_results = [r for r in results if r['metadata'].get('has_image')]
            if image_results:
                logger.info(f"Found {len(image_results)} results with image data for LLM processing")
            
            return results

        except Exception as e:
            logger.error(f"Error in hybrid search: {e}")
            # Fallback to simple text search
            try:
                return self._fallback_text_search(query, top_k)
            except Exception as fallback_error:
                logger.error(f"Fallback search also failed: {fallback_error}")
                return []

    def _fallback_text_search(self, query: str, top_k: int) -> List[Dict[str, Any]]:
        """Fallback to simple text search if hybrid fails - FIXED: includes image data"""
        search_body = {
            "size": top_k,
            "query": {
                "multi_match": {
                    "query": query,
                    "fields": ["content^2", "title", "file_name"],
                    "type": "best_fields"
                }
            },
            # FIXED: Include image_base64 in fallback search too
            "_source": ["content", "title", "file_name", "chunk_id", "metadata", 
                       "image_base64", "document_type", "has_images"]
        }

        response = self.opensearch_client.search(
            index=self.index_name,
            body=search_body
        )

        results = []
        for hit in response['hits']['hits']:
            source = hit['_source']
            
            # Get base metadata
            metadata = source.get('metadata', {})
            
            # FIXED: Add image data to metadata if available
            if source.get('image_base64'):
                metadata['has_image'] = True
                metadata['image_base64'] = source['image_base64']
                metadata['image_id'] = source.get('chunk_id', 'unknown')
                metadata['image_context'] = f"Visual content from {source.get('file_name', 'unknown file')}"
            else:
                metadata['has_image'] = False
                
            result = {
                'chunk_id': source.get('chunk_id', ''),
                'text': source.get('content', ''),
                'metadata': metadata,  # Now includes image data when available
                'score': float(hit['_score']),
                'retrieval_method': 'text_fallback',
                'source_file': source.get('file_name', ''),
                'title': source.get('title', '')
            }
            results.append(result)

        return results
