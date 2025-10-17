"""
Multi-Application Hybrid Retriever for AWS OpenSearch
Combines vector and lexical search using OpenSearch with application-specific filtering
"""

import sys
import os
import json
from typing import List, Dict, Any, Optional
from loguru import logger

# Add the parent directory (src) to the path
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from src.utils.multi_app_config_manager import MultiAppConfigManager
from src.utils.connection_manager import ConnectionManager


class MultiAppHybridRetriever:
    """
    Multi-application hybrid retriever that supports application-specific search.
    
    Features:
    - Application-specific index filtering
    - Hybrid search (vector + text) within application scope
    - Application-aware configuration
    - Multimodal support (text + images)
    - Fallback search mechanisms
    """
    
    def __init__(self, app_name: Optional[str] = None, 
                 config_path: str = "config/multi_app_config.yaml"):
        """
        Initialize multi-application hybrid retriever.
        
        Args:
            app_name: Name of the application to search within
            config_path: Path to multi-application configuration
        """
        self.config_manager = MultiAppConfigManager(config_path)
        self.app_name = app_name or self.config_manager.default_app
        self.application_info = self.config_manager.get_application_info(self.app_name)
        
        # Validate application
        if not self.config_manager.validate_application(self.app_name):
            available_apps = ', '.join(self.config_manager.get_available_applications())
            raise ValueError(f"Application '{self.app_name}' not found. Available: {available_apps}")
        
        # Get application-specific configuration
        self.app_config = self.config_manager.get_application_config(self.app_name)
        self.rag_config = self.config_manager.get_rag_config(self.app_name)
        
        # Initialize connection manager with legacy config
        legacy_config = self.config_manager.create_legacy_config(self.app_name)

        # Create temporary config file for ConnectionManager
        import tempfile
        import yaml
        import os
        temp_config_file = tempfile.NamedTemporaryFile(mode="w", suffix=".yaml", delete=False)
        yaml.dump(legacy_config, temp_config_file, default_flow_style=False)
        temp_config_file.close()
        self.connection_manager = ConnectionManager(config_path=temp_config_file.name)
        self.opensearch_client = self.connection_manager.get_opensearch_client()
        self.bedrock_client = self.connection_manager.get_bedrock_client()

        # Clean up temp file
        os.unlink(temp_config_file.name)

        # Application-specific settings
        self.index_name = self.config_manager.get_opensearch_index_name(self.app_name)
        self.embedding_model = self.app_config['bedrock']['embedding_model']
        
        # Search configuration
        search_config = self.rag_config.get('search', {})
        self.similarity_threshold = search_config.get('similarity_threshold', 0.75)
        self.max_results = search_config.get('max_results', 8)
        self.hybrid_search = search_config.get('hybrid_search', True)
        
        logger.info(f"MultiAppHybridRetriever initialized for application: {self.application_info['name']}")
        logger.info(f"Index: {self.index_name}")
        logger.info(f"Similarity threshold: {self.similarity_threshold}")
        logger.info(f"Max results: {self.max_results}")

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
            logger.error(f"Error generating embedding for {self.app_name}: {e}")
            raise

    def search(self, query: str, top_k: Optional[int] = None) -> List[Dict[str, Any]]:
        """
        Perform hybrid search combining vector and text search within application scope.
        
        Args:
            query: Search query
            top_k: Maximum number of results (uses application default if None)
            
        Returns:
            List of search results with application metadata
        """
        try:
            # Use application-specific max results if top_k not specified
            if top_k is None:
                top_k = self.max_results
            else:
                top_k = min(top_k, self.max_results)  # Respect application limits
            
            # Generate query embedding
            query_embedding = self._get_embedding(query)

            # Hybrid search query combining kNN and text search with application filter
            search_body = {
                "size": top_k,
                "query": {
                    "bool": {
                        "must": [
                            # Application filter - CRITICAL for multi-app separation
                            {
                                "term": {
                                    "application_id": self.app_name
                                }
                            }
                        ],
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
                # Include image_base64 and application metadata in source fields
                "_source": ["content", "title", "file_name", "chunk_id", "metadata", 
                           "image_base64", "document_type", "has_images", "application_id", 
                           "application_name", "s3_bucket", "s3_prefix"]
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
                
                # Add image data to metadata if available
                if source.get('image_base64'):
                    metadata['has_image'] = True
                    metadata['image_base64'] = source['image_base64']
                    metadata['image_id'] = source.get('chunk_id', 'unknown')
                    metadata['image_context'] = f"Visual content from {source.get('file_name', 'unknown file')}"
                    logger.info(f"Including image data for {source.get('file_name', 'unknown')} in search results for {self.app_name}")
                else:
                    metadata['has_image'] = False

                # Add application metadata
                metadata['application_id'] = source.get('application_id', self.app_name)
                metadata['application_name'] = source.get('application_name', self.application_info['name'])
                metadata['s3_bucket'] = source.get('s3_bucket', '')
                metadata['s3_prefix'] = source.get('s3_prefix', '')

                result = {
                    'chunk_id': source.get('chunk_id', ''),
                    'text': source.get('content', ''),
                    'metadata': metadata,
                    'score': float(hit['_score']),
                    'retrieval_method': 'hybrid_multi_app',
                    'source_file': source.get('file_name', ''),
                    'title': source.get('title', ''),
                    'application_id': source.get('application_id', self.app_name),
                    'application_name': source.get('application_name', self.application_info['name'])
                }
                results.append(result)

            logger.info(f"Hybrid search returned {len(results)} results for {self.app_name}")
            
            # Log image results for debugging
            image_results = [r for r in results if r['metadata'].get('has_image')]
            if image_results:
                logger.info(f"Found {len(image_results)} results with image data for LLM processing in {self.app_name}")
            
            return results

        except Exception as e:
            logger.error(f"Error in hybrid search for {self.app_name}: {e}")
            # Fallback to simple text search
            try:
                return self._fallback_text_search(query, top_k)
            except Exception as fallback_error:
                logger.error(f"Fallback search also failed for {self.app_name}: {fallback_error}")
                return []

    def _fallback_text_search(self, query: str, top_k: int) -> List[Dict[str, Any]]:
        """Fallback to simple text search if hybrid fails - includes application filtering"""
        search_body = {
            "size": top_k,
            "query": {
                "bool": {
                    "must": [
                        # Application filter - CRITICAL for multi-app separation
                        {
                            "term": {
                                "application_id": self.app_name
                            }
                        },
                        # Text search
                        {
                            "multi_match": {
                                "query": query,
                                "fields": ["content^2", "title", "file_name"],
                                "type": "best_fields"
                            }
                        }
                    ]
                }
            },
            # Include image_base64 and application metadata in fallback search too
            "_source": ["content", "title", "file_name", "chunk_id", "metadata", 
                       "image_base64", "document_type", "has_images", "application_id", 
                       "application_name", "s3_bucket", "s3_prefix"]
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
            
            # Add image data to metadata if available
            if source.get('image_base64'):
                metadata['has_image'] = True
                metadata['image_base64'] = source['image_base64']
                metadata['image_id'] = source.get('chunk_id', 'unknown')
                metadata['image_context'] = f"Visual content from {source.get('file_name', 'unknown file')}"
            else:
                metadata['has_image'] = False

            # Add application metadata
            metadata['application_id'] = source.get('application_id', self.app_name)
            metadata['application_name'] = source.get('application_name', self.application_info['name'])
            metadata['s3_bucket'] = source.get('s3_bucket', '')
            metadata['s3_prefix'] = source.get('s3_prefix', '')
                
            result = {
                'chunk_id': source.get('chunk_id', ''),
                'text': source.get('content', ''),
                'metadata': metadata,
                'score': float(hit['_score']),
                'retrieval_method': 'text_fallback_multi_app',
                'source_file': source.get('file_name', ''),
                'title': source.get('title', ''),
                'application_id': source.get('application_id', self.app_name),
                'application_name': source.get('application_name', self.application_info['name'])
            }
            results.append(result)

        logger.info(f"Fallback text search returned {len(results)} results for {self.app_name}")
        return results
    
    def search_by_application(self, query: str, target_app: str, top_k: Optional[int] = None) -> List[Dict[str, Any]]:
        """
        Search within a specific application (different from the retriever's default app).
        
        Args:
            query: Search query
            target_app: Target application to search within
            top_k: Maximum number of results
            
        Returns:
            List of search results from the target application
        """
        # Validate target application
        if not self.config_manager.validate_application(target_app):
            available_apps = ', '.join(self.config_manager.get_available_applications())
            raise ValueError(f"Target application '{target_app}' not found. Available: {available_apps}")
        
        # Create temporary retriever for target application
        target_retriever = MultiAppHybridRetriever(
            app_name=target_app,
            config_path=self.config_manager.config_path
        )
        
        return target_retriever.search(query, top_k)
    
    def search_across_applications(self, query: str, app_list: Optional[List[str]] = None, 
                                 top_k_per_app: int = 5) -> Dict[str, List[Dict[str, Any]]]:
        """
        Search across multiple applications.
        
        Args:
            query: Search query
            app_list: List of applications to search (searches all if None)
            top_k_per_app: Maximum results per application
            
        Returns:
            Dictionary mapping application names to their search results
        """
        if app_list is None:
            app_list = self.config_manager.get_available_applications()
        
        results_by_app = {}
        
        for app_name in app_list:
            try:
                if not self.config_manager.validate_application(app_name):
                    logger.warning(f"Skipping invalid application: {app_name}")
                    continue
                
                app_results = self.search_by_application(query, app_name, top_k_per_app)
                results_by_app[app_name] = app_results
                
                logger.info(f"Found {len(app_results)} results in application {app_name}")
                
            except Exception as e:
                logger.error(f"Error searching in application {app_name}: {e}")
                results_by_app[app_name] = []
        
        return results_by_app
    
    def get_application_stats(self) -> Dict[str, Any]:
        """Get statistics for the current application."""
        try:
            # Get document count with application filter
            count_response = self.opensearch_client.count(
                index=self.index_name,
                body={
                    "query": {
                        "term": {
                            "application_id": self.app_name
                        }
                    }
                }
            )
            
            # Get sample documents to analyze types
            sample_response = self.opensearch_client.search(
                index=self.index_name,
                body={
                    "size": 100,
                    "query": {
                        "term": {
                            "application_id": self.app_name
                        }
                    },
                    "_source": ["document_type", "has_images", "application_name"]
                }
            )
            
            # Analyze document types
            doc_types = {}
            image_count = 0
            
            for hit in sample_response['hits']['hits']:
                source = hit['_source']
                doc_type = source.get('document_type', 'unknown')
                doc_types[doc_type] = doc_types.get(doc_type, 0) + 1
                
                if source.get('has_images', False):
                    image_count += 1
            
            return {
                'application_id': self.app_name,
                'application_name': self.application_info['name'],
                'index_name': self.index_name,
                'total_documents': count_response['count'],
                'document_types': doc_types,
                'documents_with_images': image_count,
                'search_config': {
                    'similarity_threshold': self.similarity_threshold,
                    'max_results': self.max_results,
                    'hybrid_search': self.hybrid_search
                },
                'status': 'healthy'
            }
            
        except Exception as e:
            logger.error(f"Error getting application stats for {self.app_name}: {e}")
            return {
                'application_id': self.app_name,
                'status': 'error',
                'error': str(e)
            }
    
    def get_all_applications_stats(self) -> Dict[str, Dict[str, Any]]:
        """Get statistics for all available applications."""
        all_stats = {}
        
        for app_name in self.config_manager.get_available_applications():
            try:
                app_retriever = MultiAppHybridRetriever(
                    app_name=app_name,
                    config_path=self.config_manager.config_path
                )
                all_stats[app_name] = app_retriever.get_application_stats()
                
            except Exception as e:
                logger.error(f"Error getting stats for application {app_name}: {e}")
                all_stats[app_name] = {
                    'application_id': app_name,
                    'status': 'error',
                    'error': str(e)
                }
        
        return all_stats


def create_retriever_for_application(app_name: str, 
                                   config_path: str = "config/multi_app_config.yaml") -> MultiAppHybridRetriever:
    """
    Convenience function to create a retriever for a specific application.
    
    Args:
        app_name: Name of the application
        config_path: Path to multi-application configuration
        
    Returns:
        MultiAppHybridRetriever instance
    """
    return MultiAppHybridRetriever(app_name=app_name, config_path=config_path)
