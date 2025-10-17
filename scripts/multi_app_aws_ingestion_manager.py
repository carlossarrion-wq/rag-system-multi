#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
IMPORTANT: This script requires Python 3.6+ due to type annotations and f-strings.
If 'python' points to Python 2.x, use 'python3' instead.
"""
"""
Multi-Application AWS Ingestion Manager - Herramienta unificada para gestión completa de documentos multi-aplicación
Fusiona las funcionalidades de indexación, limpieza y verificación en una sola utilidad con soporte multi-aplicación

FUNCIONALIDADES:
- scan: Indexa archivos de una aplicación específica
- clean: Limpia chunks huérfanos por aplicación
- remove: Elimina archivos por ruta de OpenSearch y tracking por aplicación
- remove-by-id: Elimina archivo por ID de OpenSearch y tracking por aplicación
- remove-pattern: Elimina archivos por patrón por aplicación
- list: Lista estado completo por aplicación (OpenSearch + Tracking + S3)
- list-apps: Lista aplicaciones disponibles
"""

import sys
import json
import hashlib
import boto3
import yaml
import re
from pathlib import Path
from datetime import datetime
from typing import Dict, Any, Optional, List, Set, Tuple
from tabulate import tabulate

# Add parent directory to path
sys.path.insert(0, str(Path(__file__).parent.parent))

from src.utils.multi_app_config_manager import MultiAppConfigManager
from src.utils.connection_manager import ConnectionManager
from src.ingestion.document_loader import DocumentLoader
from src.indexing.multi_app_opensearch_indexer import MultiAppOpenSearchIndexer
from loguru import logger

import logging

logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s'
)


class MultiAppS3DocumentTracker:
    """
    Multi-application document tracker that maintains separate version tracking per application.
    Tracks document versions using S3 metadata and OpenSearch document mapping per application.
    """
    
    def __init__(self, app_name: str, config_manager: MultiAppConfigManager, tracking_base_dir: str = "data"):
        """
        Initialize multi-app S3 document version tracker.
        
        Args:
            app_name: Application name
            config_manager: Multi-app configuration manager
            tracking_base_dir: Base directory for tracking files
        """
        self.app_name = app_name
        self.config_manager = config_manager
        self.app_config = config_manager.get_application_config(app_name)
        
        # Initialize connection manager with legacy config for this app
        legacy_config = config_manager.create_legacy_config(app_name)
        
        # Create temporary config file for ConnectionManager
        import tempfile
        temp_config_file = tempfile.NamedTemporaryFile(mode='w', suffix='.yaml', delete=False)
        yaml.dump(legacy_config, temp_config_file, default_flow_style=False)
        temp_config_file.close()
        
        self.conn_manager = ConnectionManager(config_path=temp_config_file.name)
        
        # Clean up temp file
        import os
        os.unlink(temp_config_file.name)
        
        self.s3_client = self.conn_manager.get_s3_client()
        self.opensearch_client = self.conn_manager.get_opensearch_client()
        
        # Application-specific S3 and OpenSearch settings
        self.bucket_name = self.app_config['services']['s3']['bucket']
        self.documents_prefix = self.app_config['services']['s3']['documents_prefix']
        self.index_name = self.app_config['opensearch']['index_name']
        
        # Application-specific tracking file
        tracking_dir = Path(tracking_base_dir)
        tracking_dir.mkdir(parents=True, exist_ok=True)
        self.tracking_file = tracking_dir / f"s3_document_versions_{app_name}.json"
        
        self.versions: Dict[str, Dict[str, Any]] = {}
        self.load()
    
    def _calculate_s3_object_hash(self, s3_key: str) -> str:
        """Calculate hash from S3 object ETag and LastModified."""
        try:
            response = self.s3_client.head_object(Bucket=self.bucket_name, Key=s3_key)
            etag = response['ETag'].strip('"')
            last_modified = response['LastModified'].isoformat()
            
            # Combine ETag and LastModified for a unique hash
            combined = f"{etag}_{last_modified}"
            return hashlib.sha256(combined.encode()).hexdigest()
        except Exception as e:
            logger.error(f"Error calculating hash for S3 object {s3_key}: {e}")
            return ""
    
    def load(self) -> None:
        """Load version tracking data from local disk."""
        if self.tracking_file.exists():
            with open(self.tracking_file, 'r') as f:
                self.versions = json.load(f)
            logger.info(f"[{self.app_name}] Loaded version tracking for {len(self.versions)} documents")
        else:
            logger.info(f"[{self.app_name}] No existing version tracking file found")
            self.versions = {}
    
    def save(self) -> None:
        """Save version tracking data to local disk."""
        self.tracking_file.parent.mkdir(parents=True, exist_ok=True)
        with open(self.tracking_file, 'w') as f:
            json.dump(self.versions, f, indent=2)
        logger.info(f"[{self.app_name}] Saved version tracking for {len(self.versions)} documents")
    
    def has_changed(self, s3_key: str) -> bool:
        """
        Check if an S3 document has changed since last indexing.
        
        Args:
            s3_key: S3 object key
            
        Returns:
            True if document is new or has changed
        """
        if s3_key not in self.versions:
            return True
        
        current_hash = self._calculate_s3_object_hash(s3_key)
        stored_hash = self.versions[s3_key].get('hash')
        
        return current_hash != stored_hash
    
    def update_version(self, s3_key: str, doc_id: str, chunk_ids: list) -> None:
        """
        Update version information for an S3 document.
        
        Args:
            s3_key: S3 object key
            doc_id: Document ID
            chunk_ids: List of chunk IDs generated from this document
        """
        file_hash = self._calculate_s3_object_hash(s3_key)
        
        self.versions[s3_key] = {
            'app_name': self.app_name,  # Add application identifier
            'doc_id': doc_id,
            'hash': file_hash,
            'last_synced': datetime.now().isoformat(),
            'chunk_ids': chunk_ids,
            's3_key': s3_key,
            'num_chunks': len(chunk_ids)
        }
        
        logger.info(f"[{self.app_name}] Updated version info for {s3_key}: {len(chunk_ids)} chunks")
    
    def get_chunk_ids(self, s3_key: str) -> list:
        """Get chunk IDs for a document by S3 key."""
        if s3_key in self.versions:
            return self.versions[s3_key].get('chunk_ids', [])
        return []
    
    def get_chunk_ids_by_doc_id(self, doc_id: str) -> list:
        """Get chunk IDs for a document by doc_id."""
        for s3_key, info in self.versions.items():
            if info.get('doc_id') == doc_id:
                return info.get('chunk_ids', [])
        return []
    
    def get_s3_key_by_doc_id(self, doc_id: str) -> Optional[str]:
        """Get S3 key by doc_id."""
        for s3_key, info in self.versions.items():
            if info.get('doc_id') == doc_id:
                return s3_key
        return None
    
    def remove_document(self, s3_key: str) -> None:
        """Remove a document from version tracking."""
        if s3_key in self.versions:
            del self.versions[s3_key]
            logger.info(f"[{self.app_name}] Removed {s3_key} from version tracking")
    
    def list_all_documents(self) -> List[Dict[str, Any]]:
        """
        Get list of all indexed documents with their information.
        
        Returns:
            List of document information dictionaries
        """
        docs = []
        for s3_key, info in self.versions.items():
            filename = s3_key.split('/')[-1]  # Extract filename from S3 key
            docs.append({
                'app_name': self.app_name,
                'filename': filename,
                's3_key': s3_key,
                'doc_id': info.get('doc_id', 'N/A'),
                'num_chunks': info.get('num_chunks', len(info.get('chunk_ids', []))),
                'last_synced': info.get('last_synced', 'N/A')
            })
        return docs
    
    def list_s3_documents(self) -> List[str]:
        """
        List all documents in S3 bucket under documents prefix for this application.
        
        Returns:
            List of S3 keys
        """
        try:
            response = self.s3_client.list_objects_v2(
                Bucket=self.bucket_name,
                Prefix=self.documents_prefix
            )
            
            s3_keys = []
            if 'Contents' in response:
                for obj in response['Contents']:
                    key = obj['Key']
                    # Skip directories and non-document files
                    if not key.endswith('/') and any(key.lower().endswith(ext) for ext in ['.pdf', '.docx', '.txt', '.md', '.xml', '.xlsx', '.xls', '.jpg', '.jpeg', '.png']):
                        s3_keys.append(key)
            
            return s3_keys
        except Exception as e:
            logger.error(f"[{self.app_name}] Error listing S3 documents: {e}")
            return []


class MultiAppAWSIngestionManager:
    """
    Multi-application AWS ingestion manager combining all document management functionalities.
    """
    
    def __init__(self, app_name: str, config_path: str = "config/multi_app_config.yaml"):
        """
        Initialize multi-app AWS ingestion manager.
        
        Args:
            app_name: Application name
            config_path: Path to multi-app configuration file
        """
        self.app_name = app_name
        self.config_path = config_path
        
        # Initialize multi-app configuration
        logger.info(f"Initializing multi-app configuration for {app_name}...")
        self.config_manager = MultiAppConfigManager(config_path)
        
        # Validate application
        if not self.config_manager.validate_application(app_name):
            raise ValueError(f"Application '{app_name}' not found. Available: {self.config_manager.get_available_applications()}")
        
        self.app_config = self.config_manager.get_application_config(app_name)
        
        # Initialize AWS connections using legacy config
        logger.info(f"[{app_name}] Initializing AWS connections...")
        legacy_config = self.config_manager.create_legacy_config(app_name)
        
        # Create temporary config file for ConnectionManager
        import tempfile
        temp_config_file = tempfile.NamedTemporaryFile(mode='w', suffix='.yaml', delete=False)
        yaml.dump(legacy_config, temp_config_file, default_flow_style=False)
        temp_config_file.close()
        
        self.conn_manager = ConnectionManager(config_path=temp_config_file.name)
        
        # Clean up temp file
        import os
        os.unlink(temp_config_file.name)
        
        # Test connections
        connection_results = self.conn_manager.test_connections()
        for service, result in connection_results.items():
            if result['status'] == 'success':
                logger.info(f"[{app_name}] ✅ {service}: Connected successfully")
            else:
                logger.error(f"[{app_name}] ❌ {service}: {result['error']}")
                if service in ['opensearch', 'bedrock']:
                    raise Exception(f"Critical service {service} failed: {result['error']}")
        
        # Initialize components
        self.doc_loader = DocumentLoader(self.conn_manager)
        self.indexer = MultiAppOpenSearchIndexer(app_name=app_name, config_path=config_path)
        self.tracker = MultiAppS3DocumentTracker(app_name, self.config_manager)
        
        # Ensure OpenSearch index exists
        if not self.indexer.create_index():
            logger.warning(f"[{app_name}] OpenSearch index creation returned False, but continuing...")
    
    def scan_path(self, path: str = None, dry_run: bool = False) -> None:
        """
        Scan a path (S3 prefix) and index all new/modified documents for this application.
        If no path is provided, scans the default documents prefix for the application.
        
        Args:
            path: S3 path prefix to scan (optional, defaults to app documents prefix)
            dry_run: If True, only show what would be indexed
        """
        # Use application's default documents prefix if no path provided
        if path is None:
            path = self.app_config['services']['s3']['documents_prefix']
        
        logger.info(f"\n{'='*60}")
        logger.info(f"[{self.app_name}] SCANNING PATH: {path}")
        if dry_run:
            logger.info("DRY RUN MODE - No documents will be indexed")
        logger.info(f"{'='*60}")
        
        # Get all documents in the specified S3 path
        try:
            response = self.conn_manager.s3_client.list_objects_v2(
                Bucket=self.tracker.bucket_name,
                Prefix=path
            )
            
            s3_documents = []
            if 'Contents' in response:
                for obj in response['Contents']:
                    key = obj['Key']
                    # Skip directories and non-document files
                    if not key.endswith('/') and any(key.lower().endswith(ext) for ext in ['.pdf', '.docx', '.txt', '.md', '.xml', '.xlsx', '.xls', '.jpg', '.jpeg', '.png']):
                        s3_documents.append(key)
            
            if not s3_documents:
                logger.info(f"[{self.app_name}] No documents found in path: {path}")
                return
            
            logger.info(f"[{self.app_name}] Found {len(s3_documents)} documents in path")
            
            # Check for new/modified documents
            new_or_modified = []
            for s3_key in s3_documents:
                if self.tracker.has_changed(s3_key):
                    new_or_modified.append(s3_key)
            
            if not new_or_modified:
                logger.info(f"[{self.app_name}] No new or modified documents found")
                return
            
            logger.info(f"[{self.app_name}] Found {len(new_or_modified)} new/modified documents")
            
            if dry_run:
                logger.info(f"\n[DRY RUN] Documents that would be indexed:")
                for s3_key in new_or_modified:
                    filename = s3_key.split('/')[-1]
                    logger.info(f"  - {filename}")
                return
            
            # Index each new/modified document
            for i, s3_key in enumerate(new_or_modified, 1):
                filename = s3_key.split('/')[-1]
                logger.info(f"\n[{self.app_name}] [{i}/{len(new_or_modified)}] Indexing {filename}...")
                try:
                    self._sync_document(s3_key)
                except Exception as e:
                    logger.error(f"[{self.app_name}] Error indexing {filename}: {e}")
                    continue
            
            logger.info(f"\n[{self.app_name}] ✅ Scan complete! Processed {len(new_or_modified)} documents")
            
        except Exception as e:
            logger.error(f"[{self.app_name}] Error scanning path {path}: {e}")
    
    def clean_orphaned_chunks(self, dry_run: bool = False) -> None:
        """
        Clean orphaned chunks and tracking entries for this application.
        
        Args:
            dry_run: If True, only show what would be cleaned
        """
        logger.info(f"\n{'='*60}")
        logger.info(f"[{self.app_name}] CLEANING ORPHANED CHUNKS AND TRACKING ENTRIES")
        if dry_run:
            logger.info("DRY RUN MODE - No chunks or tracking entries will be deleted")
        logger.info(f"{'='*60}")
        
        # Get all S3 files for this application
        s3_files = set()
        s3_keys = set()
        try:
            response = self.conn_manager.s3_client.list_objects_v2(
                Bucket=self.tracker.bucket_name,
                Prefix=self.tracker.documents_prefix
            )
            
            if 'Contents' in response:
                for obj in response['Contents']:
                    key = obj['Key']
                    filename = key.split('/')[-1]
                    s3_files.add(filename)
                    s3_keys.add(key)
            
            logger.info(f"[{self.app_name}] Found {len(s3_files)} files in S3")
            
        except Exception as e:
            logger.error(f"[{self.app_name}] Error listing S3 files: {e}")
            return
        
        # Find orphaned tracking entries (in tracking but not in S3)
        orphaned_tracking_keys = []
        for s3_key in self.tracker.versions.keys():
            if s3_key not in s3_keys:
                orphaned_tracking_keys.append(s3_key)
        
        # Get all chunks from OpenSearch for this application
        orphaned_chunks = []
        orphaned_files_from_chunks = set()
        try:
            query = {
                "query": {
                    "bool": {
                        "must": [
                            {"match_all": {}},
                            {"term": {"application_id": self.app_name}}  # Filter by application
                        ]
                    }
                },
                "size": 10000,
                "_source": ["source_file", "file_path", "application_id"]
            }
            
            response = self.conn_manager.opensearch_client.search(
                index=self.tracker.index_name,
                body=query
            )
            
            chunks = response["hits"]["hits"]
            logger.info(f"[{self.app_name}] Found {len(chunks)} chunks in OpenSearch")
            
            # Find orphaned chunks (in OpenSearch but file not in S3)
            for chunk in chunks:
                source = chunk["_source"]
                source_file = source.get("source_file", "")
                file_path = source.get("file_path", "")
                
                chunk_file_path = source_file or file_path
                if chunk_file_path:
                    filename = chunk_file_path.split('/')[-1]
                    
                    if filename not in s3_files:
                        orphaned_chunks.append(chunk)
                        orphaned_files_from_chunks.add(filename)
            
        except Exception as e:
            logger.error(f"[{self.app_name}] Error querying OpenSearch: {e}")
            return
        
        # Combine all orphaned items
        total_orphaned_files = set()
        for key in orphaned_tracking_keys:
            filename = key.split('/')[-1]
            total_orphaned_files.add(filename)
        total_orphaned_files.update(orphaned_files_from_chunks)
        
        if not orphaned_chunks and not orphaned_tracking_keys:
            logger.info(f"[{self.app_name}] ✅ No orphaned chunks or tracking entries found")
            return
        
        logger.info(f"[{self.app_name}] Found {len(orphaned_chunks)} orphaned chunks from {len(orphaned_files_from_chunks)} files")
        logger.info(f"[{self.app_name}] Found {len(orphaned_tracking_keys)} orphaned tracking entries")
        logger.info(f"[{self.app_name}] Total orphaned files: {len(total_orphaned_files)}")
        
        if dry_run:
            logger.info(f"\n[DRY RUN] Items that would be cleaned:")
            
            if orphaned_chunks:
                logger.info(f"  OpenSearch chunks to delete:")
                for filename in sorted(orphaned_files_from_chunks):
                    chunk_count = sum(1 for chunk in orphaned_chunks 
                                    if (chunk["_source"].get("source_file", "") or chunk["_source"].get("file_path", "")).endswith(filename))
                    logger.info(f"    - {filename} ({chunk_count} chunks)")
            
            if orphaned_tracking_keys:
                logger.info(f"  Tracking entries to remove:")
                for key in sorted(orphaned_tracking_keys):
                    filename = key.split('/')[-1]
                    logger.info(f"    - {filename} (tracking entry)")
            
            return
        
        # Delete orphaned chunks from OpenSearch
        deleted_chunks_count = 0
        if orphaned_chunks:
            for chunk in orphaned_chunks:
                try:
                    self.conn_manager.opensearch_client.delete(
                        index=self.tracker.index_name,
                        id=chunk["_id"]
                    )
                    deleted_chunks_count += 1
                except Exception as e:
                    logger.error(f"[{self.app_name}] Error deleting chunk {chunk['_id']}: {e}")
        
        # Remove orphaned tracking entries
        deleted_tracking_count = 0
        for key in orphaned_tracking_keys:
            try:
                self.tracker.remove_document(key)
                deleted_tracking_count += 1
            except Exception as e:
                logger.error(f"[{self.app_name}] Error removing tracking entry {key}: {e}")
        
        # Also clean tracking entries for files that had chunks deleted
        for filename in orphaned_files_from_chunks:
            keys_to_remove = []
            for s3_key in self.tracker.versions.keys():
                if s3_key.endswith(filename):
                    keys_to_remove.append(s3_key)
            
            for key in keys_to_remove:
                self.tracker.remove_document(key)
        
        self.tracker.save()
        
        logger.info(f"[{self.app_name}] ✅ Cleaned {deleted_chunks_count} orphaned chunks and {deleted_tracking_count} orphaned tracking entries")
        logger.info(f"[{self.app_name}]    Total orphaned files processed: {len(total_orphaned_files)}")
    
    def remove_by_path(self, path: str, dry_run: bool = False) -> None:
        """
        Remove documents under a specific path from OpenSearch and tracking for this application.
        
        Args:
            path: Path prefix to remove
            dry_run: If True, only show what would be removed
        """
        logger.info(f"\n{'='*60}")
        logger.info(f"[{self.app_name}] REMOVING BY PATH: {path}")
        if dry_run:
            logger.info("DRY RUN MODE - No documents will be removed")
        logger.info(f"{'='*60}")
        
        # Find matching documents in tracking
        matching_keys = []
        for s3_key in self.tracker.versions.keys():
            if path in s3_key:
                matching_keys.append(s3_key)
        
        # Also find matching documents directly in OpenSearch with application filter
        opensearch_matches = []
        try:
            search_body = {
                "size": 10000,
                "query": {
                    "bool": {
                        "must": [
                            {"term": {"application_id": self.app_name}}  # Filter by application
                        ],
                        "should": [
                            {"wildcard": {"file_name": f"*{path}*"}},
                            {"wildcard": {"metadata.s3_key": f"*{path}*"}},
                            {"wildcard": {"source_file": f"*{path}*"}},
                            {"wildcard": {"file_path": f"*{path}*"}}
                        ],
                        "minimum_should_match": 1
                    }
                },
                "_source": ["file_name", "metadata", "source_file", "file_path", "application_id"]
            }
            
            response = self.conn_manager.opensearch_client.search(
                index=self.tracker.index_name,
                body=search_body
            )
            
            for hit in response["hits"]["hits"]:
                source = hit["_source"]
                # Try multiple fields to get file path
                file_path = (source.get("source_file") or 
                           source.get("file_path") or 
                           source.get("file_name", ""))
                
                if file_path and path in file_path:
                    opensearch_matches.append({
                        'chunk_id': hit["_id"],
                        'file_path': file_path,
                        'filename': file_path.split('/')[-1]
                    })
            
            logger.info(f"[{self.app_name}] Found {len(opensearch_matches)} chunks in OpenSearch matching path")
            
        except Exception as e:
            logger.error(f"[{self.app_name}] Error searching OpenSearch: {e}")
            opensearch_matches = []
        
        if not matching_keys and not opensearch_matches:
            logger.info(f"[{self.app_name}] No documents found matching path: {path}")
            return
        
        logger.info(f"[{self.app_name}] Found {len(matching_keys)} tracked documents and {len(opensearch_matches)} chunks matching path")
        
        if dry_run:
            logger.info(f"\n[DRY RUN] Items that would be removed:")
            
            if matching_keys:
                logger.info(f"  Tracked documents:")
                for s3_key in matching_keys:
                    filename = s3_key.split('/')[-1]
                    num_chunks = len(self.tracker.get_chunk_ids(s3_key))
                    logger.info(f"    - {filename} ({num_chunks} chunks from tracking)")
            
            if opensearch_matches:
                logger.info(f"  OpenSearch chunks:")
                file_chunks = {}
                for match in opensearch_matches:
                    filename = match['filename']
                    if filename not in file_chunks:
                        file_chunks[filename] = 0
                    file_chunks[filename] += 1
                
                for filename, count in file_chunks.items():
                    logger.info(f"    - {filename} ({count} chunks from OpenSearch)")
            
            return
        
        # PHASE 1: Remove tracked documents
        removed_count = 0
        total_chunks_removed = 0
        
        # Collect all chunk_ids FIRST, before modifying tracking
        documents_to_remove = []
        for s3_key in matching_keys:
            filename = s3_key.split('/')[-1]
            chunk_ids = self.tracker.get_chunk_ids(s3_key)
            documents_to_remove.append({
                's3_key': s3_key,
                'filename': filename,
                'chunk_ids': chunk_ids
            })
        
        # Now remove from OpenSearch and tracking
        for doc_info in documents_to_remove:
            s3_key = doc_info['s3_key']
            filename = doc_info['filename']
            chunk_ids = doc_info['chunk_ids']
            
            try:
                # Remove from OpenSearch using tracked chunk_ids
                chunks_removed_for_doc = 0
                for chunk_id in chunk_ids:
                    try:
                        self.conn_manager.opensearch_client.delete(
                            index=self.tracker.index_name,
                            id=chunk_id
                        )
                        chunks_removed_for_doc += 1
                        total_chunks_removed += 1
                    except Exception as e:
                        logger.warning(f"[{self.app_name}] Could not delete tracked chunk {chunk_id}: {e}")
                
                # Remove from tracking
                self.tracker.remove_document(s3_key)
                removed_count += 1
                logger.info(f"[{self.app_name}]   ✓ Removed {filename} ({chunks_removed_for_doc}/{len(chunk_ids)} tracked chunks)")
                
            except Exception as e:
                logger.error(f"[{self.app_name}]   ✗ Failed to remove {filename}: {e}")
        
        # PHASE 2: Remove any remaining chunks directly from OpenSearch
        untracked_chunks_removed = 0
        processed_files = set()
        
        for match in opensearch_matches:
            chunk_id = match['chunk_id']
            filename = match['filename']
            
            # Skip if this file was already processed in Phase 1
            file_already_processed = any(doc['filename'] == filename for doc in documents_to_remove)
            if file_already_processed:
                continue
            
            try:
                self.conn_manager.opensearch_client.delete(
                    index=self.tracker.index_name,
                    id=chunk_id
                )
                untracked_chunks_removed += 1
                processed_files.add(filename)
            except Exception as e:
                logger.warning(f"[{self.app_name}] Could not delete OpenSearch chunk {chunk_id}: {e}")
        
        if untracked_chunks_removed > 0:
            logger.info(f"[{self.app_name}]   ✓ Removed {untracked_chunks_removed} additional chunks from OpenSearch for {len(processed_files)} files")
        
        self.tracker.save()
        
        total_removed = total_chunks_removed + untracked_chunks_removed
        logger.info(f"[{self.app_name}] ✅ Removed {removed_count} tracked documents ({total_chunks_removed} tracked chunks) + {untracked_chunks_removed} OpenSearch chunks = {total_removed} total chunks")
    
    def remove_by_id(self, doc_id: str, dry_run: bool = False) -> None:
        """
        Remove a document by ID from OpenSearch and tracking for this application.
        
        Args:
            doc_id: Document ID to remove
            dry_run: If True, only show what would be removed
        """
        logger.info(f"\n{'='*60}")
        logger.info(f"[{self.app_name}] REMOVING BY ID: {doc_id}")
        if dry_run:
            logger.info("DRY RUN MODE - No document will be removed")
        logger.info(f"{'='*60}")
        
        # Find document by ID
        s3_key = self.tracker.get_s3_key_by_doc_id(doc_id)
        if not s3_key:
            logger.error(f"[{self.app_name}] Document with ID {doc_id} not found in tracking")
            return
        
        filename = s3_key.split('/')[-1]
        chunk_ids = self.tracker.get_chunk_ids_by_doc_id(doc_id)
        
        logger.info(f"[{self.app_name}] Found document: {filename} ({len(chunk_ids)} chunks)")
        
        if dry_run:
            logger.info(f"[DRY RUN] Would remove: {filename} ({len(chunk_ids)} chunks)")
            return
        
        # Remove from OpenSearch
        removed_chunks = 0
        for chunk_id in chunk_ids:
            try:
                self.conn_manager.opensearch_client.delete(
                    index=self.tracker.index_name,
                    id=chunk_id
                )
                removed_chunks += 1
            except Exception as e:
                logger.debug(f"[{self.app_name}] Could not delete chunk {chunk_id}: {e}")
        
        # Remove from tracking
        self.tracker.remove_document(s3_key)
        self.tracker.save()
        
        logger.info(f"[{self.app_name}] ✅ Removed {filename} ({removed_chunks} chunks)")
    
    def remove_by_pattern(self, pattern: str, dry_run: bool = False) -> None:
        """
        Remove documents matching a regex pattern from OpenSearch and tracking for this application.
        
        Args:
            pattern: Regex pattern to match
            dry_run: If True, only show what would be removed
        """
        logger.info(f"\n{'='*60}")
        logger.info(f"[{self.app_name}] REMOVING BY PATTERN: {pattern}")
        if dry_run:
            logger.info("DRY RUN MODE - No documents will be removed")
        logger.info(f"{'='*60}")
        
        try:
            regex = re.compile(pattern)
        except re.error as e:
            logger.error(f"[{self.app_name}] Invalid regex pattern: {e}")
            return
        
        # Find matching documents in tracking
        matching_keys = []
        for s3_key in self.tracker.versions.keys():
            if regex.search(s3_key):
                matching_keys.append(s3_key)
        
        # Also find matching documents directly in OpenSearch with application filter
        opensearch_matches = []
        try:
            query = {
                "query": {
                    "bool": {
                        "must": [
                            {"match_all": {}},
                            {"term": {"application_id": self.app_name}}  # Filter by application
                        ]
                    }
                },
                "size": 10000,
                "_source": ["source_file", "file_path", "application_id"]
            }
            
            response = self.conn_manager.opensearch_client.search(
                index=self.tracker.index_name,
                body=query
            )
            
            for hit in response["hits"]["hits"]:
                source = hit["_source"]
                file_path = source.get("source_file") or source.get("file_path", "")
                if file_path and regex.search(file_path):
                    opensearch_matches.append({
                        'chunk_id': hit["_id"],
                        'file_path': file_path,
                        'filename': file_path.split('/')[-1]
                    })
            
            logger.info(f"[{self.app_name}] Found {len(opensearch_matches)} chunks in OpenSearch matching pattern")
            
        except Exception as e:
            logger.error(f"[{self.app_name}] Error searching OpenSearch: {e}")
            opensearch_matches = []
        
        if not matching_keys and not opensearch_matches:
            logger.info(f"[{self.app_name}] No documents found matching pattern: {pattern}")
            return
        
        logger.info(f"[{self.app_name}] Found {len(matching_keys)} tracked documents and {len(opensearch_matches)} chunks matching pattern")
        
        if dry_run:
            logger.info(f"\n[DRY RUN] Items that would be removed:")
            
            if matching_keys:
                logger.info(f"  Tracked documents:")
                for s3_key in matching_keys:
                    filename = s3_key.split('/')[-1]
                    num_chunks = len(self.tracker.get_chunk_ids(s3_key))
                    logger.info(f"    - {filename} ({num_chunks} chunks from tracking)")
            
            if opensearch_matches:
                logger.info(f"  OpenSearch chunks:")
                file_chunks = {}
                for match in opensearch_matches:
                    filename = match['filename']
                    if filename not in file_chunks:
                        file_chunks[filename] = 0
                    file_chunks[filename] += 1
                
                for filename, count in file_chunks.items():
                    logger.info(f"    - {filename} ({count} chunks from OpenSearch)")
            
            return
        
        # PHASE 1: Remove tracked documents
        removed_count = 0
        total_chunks_removed = 0
        
        # Collect all chunk_ids FIRST, before modifying tracking
        documents_to_remove = []
        for s3_key in matching_keys:
            filename = s3_key.split('/')[-1]
            chunk_ids = self.tracker.get_chunk_ids(s3_key)
            documents_to_remove.append({
                's3_key': s3_key,
                'filename': filename,
                'chunk_ids': chunk_ids
            })
        
        # Now remove from OpenSearch and tracking
        for doc_info in documents_to_remove:
            s3_key = doc_info['s3_key']
            filename = doc_info['filename']
            chunk_ids = doc_info['chunk_ids']
            
            try:
                # Remove from OpenSearch
                chunks_removed_for_doc = 0
                for chunk_id in chunk_ids:
                    try:
                        self.conn_manager.opensearch_client.delete(
                            index=self.tracker.index_name,
                            id=chunk_id
                        )
                        chunks_removed_for_doc += 1
                        total_chunks_removed += 1
                    except Exception as e:
                        logger.warning(f"[{self.app_name}] Could not delete chunk {chunk_id}: {e}")
                
                # Remove from tracking
                self.tracker.remove_document(s3_key)
                removed_count += 1
                logger.info(f"[{self.app_name}]   ✓ Removed {filename} ({chunks_removed_for_doc}/{len(chunk_ids)} chunks)")
                
            except Exception as e:
                logger.error(f"[{self.app_name}]   ✗ Failed to remove {filename}: {e}")
        
        # PHASE 2: Remove untracked chunks directly from OpenSearch
        untracked_chunks_removed = 0
        processed_files = set()
        
        for match in opensearch_matches:
            chunk_id = match['chunk_id']
            filename = match['filename']
            
            # Skip if this file was already processed in Phase 1
            file_already_processed = any(doc['filename'] == filename for doc in documents_to_remove)
            if file_already_processed:
                continue
            
            try:
                self.conn_manager.opensearch_client.delete(
                    index=self.tracker.index_name,
                    id=chunk_id
                )
                untracked_chunks_removed += 1
                processed_files.add(filename)
            except Exception as e:
                logger.warning(f"[{self.app_name}] Could not delete untracked chunk {chunk_id}: {e}")
        
        if untracked_chunks_removed > 0:
            logger.info(f"[{self.app_name}]   ✓ Removed {untracked_chunks_removed} untracked chunks from {len(processed_files)} files")
        
        self.tracker.save()
        
        total_removed = total_chunks_removed + untracked_chunks_removed
        logger.info(f"[{self.app_name}] ✅ Removed {removed_count} tracked documents ({total_chunks_removed} chunks) + {untracked_chunks_removed} untracked chunks = {total_removed} total chunks")
    
    def list_comprehensive(self) -> None:
        """
        List comprehensive status showing OpenSearch, Tracking, and S3 status for this application.
        """
        logger.info(f"\n{'='*80}")
        logger.info(f"[{self.app_name}] COMPREHENSIVE DOCUMENT STATUS")
        logger.info(f"{'='*80}")
        
        # Get data from all sources
        tracking_docs = {info['s3_key']: info for info in self.tracker.list_all_documents()}
        s3_files = set(self.tracker.list_s3_documents())
        
        # Get OpenSearch documents for this application
        opensearch_docs = {}
        try:
            query = {
                "query": {
                    "bool": {
                        "must": [
                            {"match_all": {}},
                            {"term": {"application_id": self.app_name}}  # Filter by application
                        ]
                    }
                },
                "size": 10000,
                "_source": ["source_file", "file_path", "application_id"]
            }
            
            response = self.conn_manager.opensearch_client.search(
                index=self.tracker.index_name,
                body=query
            )
            
            for hit in response["hits"]["hits"]:
                source = hit["_source"]
                file_path = source.get("source_file") or source.get("file_path", "")
                if file_path:
                    if file_path not in opensearch_docs:
                        opensearch_docs[file_path] = 0
                    opensearch_docs[file_path] += 1
                    
        except Exception as e:
            logger.error(f"[{self.app_name}] Error querying OpenSearch: {e}")
        
        # Combine all files
        all_files = set()
        all_files.update(tracking_docs.keys())
        all_files.update(s3_files)
        
        # Add files from OpenSearch
        for file_path in opensearch_docs.keys():
            # Try to match with S3 keys first
            matched = False
            for s3_file in s3_files:
                if file_path.endswith(s3_file.split('/')[-1]):
                    all_files.add(s3_file)
                    matched = True
                    break
            
            # If no S3 match found, add the OpenSearch file path directly
            if not matched:
                all_files.add(file_path)
        
        if not all_files:
            logger.info(f"[{self.app_name}] No files found in any source")
            return
        
        # Prepare table data
        table_data = []
        for file_key in sorted(all_files):
            filename = file_key.split('/')[-1]
            
            # Check tracking
            in_tracking = "✅" if file_key in tracking_docs else "❌"
            tracking_chunks = tracking_docs[file_key]['num_chunks'] if file_key in tracking_docs else 0
            
            # Check S3
            in_s3 = "✅" if file_key in s3_files else "❌"
            
            # Check OpenSearch (match by filename)
            opensearch_chunks = 0
            in_opensearch = "❌"
            for os_path, chunk_count in opensearch_docs.items():
                if os_path.endswith(filename):
                    opensearch_chunks = chunk_count
                    in_opensearch = "✅"
                    break
            
            # Status summary
            status = "🟢 OK"
            if in_tracking == "❌" and in_opensearch == "✅":
                status = "🟡 UNTRACKED"
            elif in_s3 == "❌" and (in_tracking == "✅" or in_opensearch == "✅"):
                status = "🔴 ORPHANED"
            elif in_opensearch == "❌" and in_tracking == "✅":
                status = "🟠 NOT_INDEXED"
            
            table_data.append([
                filename[:40] + "..." if len(filename) > 40 else filename,
                in_opensearch,
                opensearch_chunks,
                in_tracking,
                tracking_chunks,
                in_s3,
                status
            ])
        
        # Display table
        headers = ['Filename', 'OpenSearch', 'OS Chunks', 'Tracking', 'TR Chunks', 'S3', 'Status']
        print(f"\n[{self.app_name}] Document Status:")
        print(tabulate(table_data, headers=headers, tablefmt='grid'))
        
        # Summary
        total_files = len(all_files)
        ok_files = sum(1 for row in table_data if row[6] == "🟢 OK")
        orphaned_files = sum(1 for row in table_data if row[6] == "🔴 ORPHANED")
        untracked_files = sum(1 for row in table_data if row[6] == "🟡 UNTRACKED")
        not_indexed_files = sum(1 for row in table_data if row[6] == "🟠 NOT_INDEXED")
        
        logger.info(f"\n[{self.app_name}] 📊 SUMMARY:")
        logger.info(f"Total files: {total_files}")
        logger.info(f"🟢 OK: {ok_files}")
        logger.info(f"🔴 Orphaned: {orphaned_files}")
        logger.info(f"🟡 Untracked: {untracked_files}")
        logger.info(f"🟠 Not indexed: {not_indexed_files}")
    
    def _sync_document(self, s3_key: str) -> None:
        """
        Sync a single document from S3 to OpenSearch for this application.
        
        Args:
            s3_key: S3 object key
        """
        filename = s3_key.split('/')[-1]
        
        # Remove old chunks if document was previously indexed
        old_chunk_ids = self.tracker.get_chunk_ids(s3_key)
        if old_chunk_ids:
            logger.info(f"[{self.app_name}] Removing {len(old_chunk_ids)} old chunks...")
            for chunk_id in old_chunk_ids:
                try:
                    self.conn_manager.opensearch_client.delete(
                        index=self.tracker.index_name,
                        id=chunk_id
                    )
                except Exception as e:
                    logger.debug(f"[{self.app_name}] Could not delete chunk {chunk_id}: {e}")
        
        # Download and process the document from S3
        try:
            # Download file from S3 to temporary location
            temp_file = f"/tmp/{filename}"
            self.conn_manager.s3_client.download_file(
                self.tracker.bucket_name,
                s3_key,
                temp_file
            )
            
            # Check if it's an image file
            file_ext = Path(temp_file).suffix.lower()
            is_image = file_ext in ['.jpg', '.jpeg', '.png']
            
            # Load document
            document = self.doc_loader.load_document(temp_file)
            if not document:
                logger.error(f"[{self.app_name}] Failed to load document: {filename}")
                return
            
            if is_image:
                # For images, add descriptive content
                if not document.get('content'):
                    image_info = document.get('images', [{}])[0] if document.get('images') else {}
                    image_format = image_info.get('format', 'unknown')
                    image_size = image_info.get('size', (0, 0))
                    
                    document['content'] = f"Image: {filename}\nFormat: {image_format}\nSize: {image_size[0]}x{image_size[1]} pixels\nThis is a visual document that contains graphical information."
                
                # For images, create a single chunk with multimodal embedding
                chunk_id = f"{document['file_hash']}_img_0"
                chunk_ids = [chunk_id]
            else:
                # Get the chunk IDs that were created (estimate based on content)
                estimated_chunks = len(document.get('content', '')) // 1000 + 1
                chunk_ids = [f"{document['file_hash']}_{i}" for i in range(estimated_chunks)]
            
            # Index the document
            success = self.indexer.index_document(document)
            if not success:
                logger.error(f"[{self.app_name}] Failed to index document: {filename}")
                return
            
            # Update version tracking
            doc_id_to_track = document.doc_id if hasattr(document, 'doc_id') else document['file_hash']
            self.tracker.update_version(s3_key, doc_id_to_track, chunk_ids)
            self.tracker.save()
            
            # Clean up temporary file
            try:
                Path(temp_file).unlink()
            except FileNotFoundError:
                pass
            
            logger.info(f"[{self.app_name}] ✓ Successfully indexed {filename} ({len(chunk_ids)} chunks)")
            
        except Exception as e:
            logger.error(f"[{self.app_name}] Error syncing document {filename}: {e}")
            # Clean up temporary file on error
            try:
                Path(f"/tmp/{filename}").unlink()
            except FileNotFoundError:
                pass


def list_applications(config_path: str = "config/multi_app_config.yaml") -> None:
    """List all available applications."""
    try:
        config_manager = MultiAppConfigManager(config_path)
        apps = config_manager.get_available_applications()
        
        logger.info(f"\n📱 Available Applications:")
        logger.info("=" * 60)
        
        for app_name in apps:
            app_config = config_manager.get_application_config(app_name)
            # Get the raw application config for display
            raw_app_config = config_manager.applications.get(app_name, {})
            
            logger.info(f"🔹 ID: {app_name}")
            logger.info(f"   Name: {raw_app_config.get('name', app_name.upper())}")
            logger.info(f"   Description: {raw_app_config.get('description', 'No description available')}")
            logger.info(f"   Index: {app_config['opensearch']['index_name']}")
            logger.info(f"   S3 Bucket: {app_config['services']['s3']['bucket']}")
            logger.info(f"   S3 Prefix: {app_config['services']['s3']['documents_prefix']}")
            logger.info("-" * 40)
        
    except Exception as e:
        logger.error(f"Error listing applications: {e}")


def main():
    """Main function with command-line interface."""
    import argparse
    
    parser = argparse.ArgumentParser(
        description="Multi-Application AWS Ingestion Manager - Herramienta unificada para gestión completa de documentos multi-aplicación",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Ejemplos de uso:

LISTAR APLICACIONES:
  # Ver aplicaciones disponibles
  python multi_app_aws_ingestion_manager.py list-apps

INDEXACIÓN:
  # Escanear e indexar documentos de una aplicación (usa prefix por defecto)
  python multi_app_aws_ingestion_manager.py --app gadea scan
  
  # Escanear ruta específica
  python multi_app_aws_ingestion_manager.py --app pds scan --path documents/nuevos/
  
  # Modo dry-run para ver qué se indexaría
  python multi_app_aws_ingestion_manager.py --app gadea scan --dry-run

LIMPIEZA:
  # Limpiar chunks huérfanos de una aplicación
  python multi_app_aws_ingestion_manager.py --app gadea clean
  
  # Modo dry-run para ver qué se limpiaría
  python multi_app_aws_ingestion_manager.py --app pds clean --dry-run

ELIMINACIÓN:
  # Eliminar documentos por ruta de una aplicación
  python multi_app_aws_ingestion_manager.py --app gadea remove --path documents/old/
  
  # Eliminar documento por ID de una aplicación
  python multi_app_aws_ingestion_manager.py --app pds remove-by-id abc123def456
  
  # Eliminar documentos por patrón regex de una aplicación
        python multi_app_aws_ingestion_manager.py --app gadea remove-pattern ".*\\.pdf$"
  
  # Modo dry-run para cualquier eliminación
  python multi_app_aws_ingestion_manager.py --app pds remove --path documents/old/ --dry-run

LISTADO:
  # Ver estado completo de documentos de una aplicación
  python multi_app_aws_ingestion_manager.py --app gadea list

ESTADOS EN EL LISTADO:
  🟢 OK        - Archivo presente en OpenSearch, Tracking y S3
  🔴 ORPHANED  - Chunks en OpenSearch/Tracking pero archivo no existe en S3
  🟡 UNTRACKED - Chunks en OpenSearch pero no en Tracking
  🟠 NOT_INDEXED - Archivo en Tracking pero no indexado en OpenSearch
        """
    )
    
    # Global options
    parser.add_argument(
        '--config',
        default='config/multi_app_config.yaml',
        help='Archivo de configuración multi-aplicación (default: config/multi_app_config.yaml)'
    )
    
    parser.add_argument(
        '--app',
        help='Aplicación a usar (requerido para todos los comandos excepto list-apps)'
    )
    
    subparsers = parser.add_subparsers(dest='command', help='Comandos disponibles')
    
    # List-apps command
    list_apps_parser = subparsers.add_parser('list-apps', help='Listar aplicaciones disponibles')
    
    # Scan command
    scan_parser = subparsers.add_parser('scan', help='Escanear e indexar documentos')
    scan_parser.add_argument('--path', help='Ruta S3 a escanear (opcional, usa prefix por defecto de la app)')
    scan_parser.add_argument('--dry-run', action='store_true', help='Solo mostrar qué se indexaría')
    
    # Clean command
    clean_parser = subparsers.add_parser('clean', help='Limpiar chunks huérfanos')
    clean_parser.add_argument('--dry-run', action='store_true', help='Solo mostrar qué se limpiaría')
    
    # Remove command
    remove_parser = subparsers.add_parser('remove', help='Eliminar documentos por ruta')
    remove_parser.add_argument('--path', required=True, help='Ruta a eliminar (ej: documents/old/)')
    remove_parser.add_argument('--dry-run', action='store_true', help='Solo mostrar qué se eliminaría')
    
    # Remove-by-id command
    remove_id_parser = subparsers.add_parser('remove-by-id', help='Eliminar documento por ID')
    remove_id_parser.add_argument('id', help='ID del documento a eliminar')
    remove_id_parser.add_argument('--dry-run', action='store_true', help='Solo mostrar qué se eliminaría')
    
    # Remove-pattern command
    remove_pattern_parser = subparsers.add_parser('remove-pattern', help='Eliminar documentos por patrón regex')
    remove_pattern_parser.add_argument('pattern', help='Patrón regex para buscar documentos')
    remove_pattern_parser.add_argument('--dry-run', action='store_true', help='Solo mostrar qué se eliminaría')
    
    # List command
    list_parser = subparsers.add_parser('list', help='Listar estado completo de documentos')
    
    args = parser.parse_args()
    
    if not args.command:
        parser.print_help()
        return 1
    
    # Handle list-apps command (doesn't require --app)
    if args.command == 'list-apps':
        list_applications(config_path=args.config)
        return 0
    
    # All other commands require --app
    if not args.app:
        logger.error("Error: --app is required for all commands except 'list-apps'")
        parser.print_help()
        return 1
    
    # Initialize manager
    try:
        manager = MultiAppAWSIngestionManager(app_name=args.app, config_path=args.config)
    except Exception as e:
        logger.error(f"Failed to initialize Multi-App AWS Ingestion Manager: {e}")
        return 1
    
    # Execute command
    try:
        if args.command == 'scan':
            manager.scan_path(args.path, dry_run=args.dry_run)
        
        elif args.command == 'clean':
            manager.clean_orphaned_chunks(dry_run=args.dry_run)
        
        elif args.command == 'remove':
            manager.remove_by_path(args.path, dry_run=args.dry_run)
        
        elif args.command == 'remove-by-id':
            manager.remove_by_id(args.id, dry_run=args.dry_run)
        
        elif args.command == 'remove-pattern':
            manager.remove_by_pattern(args.pattern, dry_run=args.dry_run)
        
        elif args.command == 'list':
            manager.list_comprehensive()
        
        return 0
        
    except Exception as e:
        logger.error(f"Error executing command '{args.command}': {e}")
        return 1


if __name__ == "__main__":
    sys.exit(main())
