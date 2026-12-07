"""
ServiceNow API Client

This module provides functionality to interact with ServiceNow APIs
to fetch ticket information and journal entries.

Based on the ServiceNow OpenAPI specification for journal entry APIs.
"""
import requests
import base64
from typing import List, Dict, Optional, Any
import os
import logging


logger = logging.getLogger(__name__)


class ServiceNowAPIError(Exception):
    """Structured exception for ServiceNow API failures."""

    def __init__(
        self,
        message: str,
        status_code: int = 500,
        service_message: Optional[str] = None,
        service_detail: Optional[str] = None,
        service_status: Optional[str] = None,
        response_body: Optional[Any] = None,
    ):
        super().__init__(message)
        self.message = message
        self.status_code = status_code
        self.service_message = service_message
        self.service_detail = service_detail
        self.service_status = service_status
        self.response_body = response_body

    def to_response_detail(self) -> Dict[str, Any]:
        detail: Dict[str, Any] = {
            "message": self.message,
            "status_code": self.status_code,
        }
        if self.service_status is not None:
            detail["service_status"] = self.service_status
        if self.service_message is not None:
            detail["service_message"] = self.service_message
        if self.service_detail is not None:
            detail["service_detail"] = self.service_detail
        if self.response_body is not None:
            detail["service_response"] = self.response_body
        return detail


class ServiceNowClient:
    """
    Client for interacting with ServiceNow APIs
    
    Supports:
    - Getting Case SysID from ticket number
    - Fetching journal entries for a ticket
    """
    
    def __init__(
        self,
        base_url: Optional[str] = None,
        username: Optional[str] = None,
        password: Optional[str] = None
    ):
        """
        Initialize ServiceNow client
        
        Args:
            base_url: ServiceNow instance URL (or set SERVICENOW_URL env var)
            username: ServiceNow username (or set SERVICENOW_USERNAME env var) - REQUIRED
            password: ServiceNow password (or set SERVICENOW_PASSWORD env var) - REQUIRED
        
        Raises:
            ValueError: If username or password is not provided
        """
        self.base_url = (base_url or os.getenv('SERVICENOW_URL', '')).rstrip('/')
        if not self.base_url:
            raise ValueError(
                "ServiceNow URL is required. Set SERVICENOW_URL environment variable "
                "or pass base_url to constructor."
            )
        self.username = username or os.getenv('SERVICENOW_USERNAME')
        self.password = password or os.getenv('SERVICENOW_PASSWORD')
        
        # Credentials are mandatory
        if not self.username or not self.password:
            raise ValueError(
                "ServiceNow credentials are required. Set SERVICENOW_USERNAME and "
                "SERVICENOW_PASSWORD environment variables or pass them to constructor."
            )
        
        # Create Basic Auth header
        credentials = f"{self.username}:{self.password}"
        encoded_credentials = base64.b64encode(credentials.encode()).decode()
        self.headers = {
            'Authorization': f'Basic {encoded_credentials}',
            'Content-Type': 'application/json',
            'Accept': 'application/json'
        }
    
    def get_ticket_numbers(
        self,
        query: Optional[str] = None,
        limit: int = 100,
        fields: Optional[List[str]] = None
    ) -> List[Dict]:
        """
        Get ticket numbers using ServiceNow table API query
        
        This uses the standard ServiceNow REST API table endpoint to query tickets.
        You can filter by any field using sysparm_query parameter.
        
        Args:
            query: ServiceNow query string (e.g., "state=6^ORstate=7" for resolved/closed)
                   If None, returns recent tickets
            limit: Maximum number of tickets to return (default: 100)
            fields: List of fields to return (default: ['number', 'sys_id', 'state', 'sys_created_on'])
        
        Returns:
            List of ticket dictionaries with requested fields
        
        Examples:
            # Get resolved tickets
            tickets = client.get_ticket_numbers(query="state=6^ORstate=7", limit=10)
            
            # Get tickets created today
            tickets = client.get_ticket_numbers(query="sys_created_on>=javascript:gs.beginningOfToday()")
            
            # Get tickets by category
            tickets = client.get_ticket_numbers(query="category=LINK DOWN")
        """
        url = f"{self.base_url}/api/now/table/x_sitl_telco_sify_sify_case"
        
        # Default fields to return
        if fields is None:
            fields = ['number', 'sys_id', 'state', 'sys_created_on', 'category', 'short_description']
        
        params = {
            'sysparm_fields': ','.join(fields),
            'sysparm_limit': str(limit),
            'sysparm_display_value': 'true'  # Return display values instead of sys_ids
        }
        
        # Add query if provided
        if query:
            params['sysparm_query'] = query
        else:
            # Default: get recent tickets ordered by creation date
            params['sysparm_query'] = 'ORDERBYsys_created_onDESC'
        
        try:
            response = requests.get(url, headers=self.headers, params=params, timeout=30)
            response.raise_for_status()
            
            data = response.json()
            
            # Standard ServiceNow table API returns: {"result": [{...}, {...}]}
            if 'result' in data and isinstance(data['result'], list):
                return data['result']
            
            return []
            
        except requests.exceptions.HTTPError as e:
            if e.response.status_code == 404:
                return []
            try:
                error_data = e.response.json()
                error_msg = error_data.get('message', error_data.get('error', {}).get('message', str(e)))
            except:
                error_msg = str(e)
            raise Exception(f"Failed to get ticket numbers: {error_msg}")
        except requests.exceptions.RequestException as e:
            raise Exception(f"Error calling ServiceNow API: {e}")
    
    def get_case_sys_id(self, ticket_number: str) -> Optional[str]:
        """
        Get Case SysID from ticket number
        
        Args:
            ticket_number: Ticket number (e.g., "CS4539394M")
            
        Returns:
            Case SysID if found, None otherwise
            
        Raises:
            requests.RequestException: If API call fails
        """
        url = f"{self.base_url}/api/now/table/x_sitl_telco_sify_sify_case"
        params = {
            'number': ticket_number,
            'sysparm_fields': 'sys_id'
        }
        
        try:
            response = requests.get(url, headers=self.headers, params=params, timeout=30)
            response.raise_for_status()
            
            data = response.json()
            
            # Response format: {"data": "sys_id_string"}
            if 'data' in data:
                return data['data']
            
            # Alternative format: {"result": [{"sys_id": "..."}]}
            if 'result' in data and isinstance(data['result'], list) and len(data['result']) > 0:
                return data['result'][0].get('sys_id')
            
            return None
            
        except requests.exceptions.HTTPError as e:
            if e.response.status_code == 404:
                return None
            raise Exception(f"Failed to get Case SysID for ticket {ticket_number}: {e}")
        except requests.exceptions.RequestException as e:
            raise Exception(f"Error calling ServiceNow API: {e}")

    def update_case_work_notes(
        self,
        sys_id: str,
        work_notes: str,
        assignment_group: Optional[str] = None,
        assigned_to: Optional[str] = None,
        is_stl_field_task_required: Optional[bool] = None,
        u_field_scheduled_date: Optional[str] = None,
    ) -> Dict[str, Any]:
        """
        Update a case record through the ServiceNow table API.

        Args:
            sys_id: Case SysID
            work_notes: Work notes text to add to the case
            assignment_group: Optional assignment group
            assigned_to: Optional assignee
            is_stl_field_task_required: Optional STL field task flag
            u_field_scheduled_date: Optional scheduled date/time

        Returns:
            Raw ServiceNow response JSON
        """
        if not sys_id or not sys_id.strip():
            raise ValueError("sys_id is required")
        if not work_notes or not work_notes.strip():
            raise ValueError("work_notes is required")

        url = f"{self.base_url}/api/now/table/x_sitl_telco_sify_sify_case/{sys_id.strip()}"
        payload: Dict[str, Any] = {
            "work_notes": work_notes,
        }

        if assignment_group is not None:
            payload["assignment_group"] = assignment_group
        if assigned_to is not None:
            payload["assigned_to"] = assigned_to
        if is_stl_field_task_required is not None:
            payload["is_stl_field_task_required"] = is_stl_field_task_required
        if u_field_scheduled_date is not None:
            payload["u_field_scheduled_date"] = u_field_scheduled_date

        logger.debug(
            "ServiceNow update_case_work_notes request: url=%s sys_id=%s payload_keys=%s work_notes_length=%d",
            url,
            sys_id.strip(),
            sorted(payload.keys()),
            len(work_notes),
        )

        try:
            response = requests.put(url, headers=self.headers, json=payload, timeout=30)
            logger.debug(
                "ServiceNow update_case_work_notes response: status_code=%s content_type=%s",
                response.status_code,
                response.headers.get("Content-Type"),
            )
            response.raise_for_status()
            return response.json()
        except requests.exceptions.HTTPError as e:
            logger.error(
                "ServiceNow update_case_work_notes HTTP error: sys_id=%s status_code=%s body=%s",
                sys_id.strip(),
                e.response.status_code if e.response is not None else None,
                e.response.text[:1000] if e.response is not None and e.response.text else "",
            )
            response_body: Optional[Any] = None
            service_message: Optional[str] = None
            service_detail: Optional[str] = None
            service_status: Optional[str] = None
            try:
                response_body = e.response.json() if e.response is not None else None
                if isinstance(response_body, dict):
                    error_obj = response_body.get("error", {})
                    if isinstance(error_obj, dict):
                        service_message = error_obj.get("message")
                        service_detail = error_obj.get("detail")
                    service_status = response_body.get("status")
                error_msg = service_message or str(e)
            except Exception:
                response_body = e.response.text[:1000] if e.response is not None and e.response.text else None
                error_msg = str(e)
            raise ServiceNowAPIError(
                message=f"Failed to update case {sys_id} work notes: {error_msg}",
                status_code=e.response.status_code if e.response is not None else 500,
                service_message=service_message,
                service_detail=service_detail,
                service_status=service_status,
                response_body=response_body,
            )
        except requests.exceptions.RequestException as e:
            logger.error(
                "ServiceNow update_case_work_notes request exception: sys_id=%s error=%s",
                sys_id.strip(),
                str(e),
            )
            raise ServiceNowAPIError(
                message=f"Error calling ServiceNow API: {e}",
                status_code=503,
            )

    def update_task_record(
        self,
        sys_id: str,
        state: str,
        work_notes: str,
        table: Optional[str] = None,
    ) -> Dict[str, Any]:
        """
        Update a ServiceNow task record with state and work notes via table API PATCH.

        Args:
            sys_id: Task sys_id
            state: Task state value to set
            work_notes: Work notes text to add to the task
            table: ServiceNow table name (default: WORKNOTE_SERVICENOW_TASK_TABLE env var
                   or x_sitl_goinfinit_sify_task)

        Returns:
            Raw ServiceNow response JSON
        """
        if not sys_id or not sys_id.strip():
            raise ValueError("sys_id is required")
        if not state or not str(state).strip():
            raise ValueError("state is required")
        if not work_notes or not work_notes.strip():
            raise ValueError("work_notes is required")

        table_name = table or os.getenv(
            "WORKNOTE_SERVICENOW_TASK_TABLE",
            "x_sitl_goinfinit_sify_task",
        )
        url = f"{self.base_url}/api/now/table/{table_name}/{sys_id.strip()}"
        payload = {
            "state": str(state).strip(),
            "work_notes": work_notes,
        }

        logger.debug(
            "ServiceNow update_task_record request: url=%s sys_id=%s payload_keys=%s work_notes_length=%d",
            url,
            sys_id.strip(),
            sorted(payload.keys()),
            len(work_notes),
        )

        try:
            response = requests.patch(url, headers=self.headers, json=payload, timeout=30)
            logger.debug(
                "ServiceNow update_task_record response: status_code=%s content_type=%s",
                response.status_code,
                response.headers.get("Content-Type"),
            )
            response.raise_for_status()
            return response.json()
        except requests.exceptions.HTTPError as e:
            logger.error(
                "ServiceNow update_task_record HTTP error: sys_id=%s status_code=%s body=%s",
                sys_id.strip(),
                e.response.status_code if e.response is not None else None,
                e.response.text[:1000] if e.response is not None and e.response.text else "",
            )
            response_body: Optional[Any] = None
            service_message: Optional[str] = None
            service_detail: Optional[str] = None
            service_status: Optional[str] = None
            try:
                response_body = e.response.json() if e.response is not None else None
                if isinstance(response_body, dict):
                    error_obj = response_body.get("error", {})
                    if isinstance(error_obj, dict):
                        service_message = error_obj.get("message")
                        service_detail = error_obj.get("detail")
                    service_status = response_body.get("status")
                error_msg = service_message or str(e)
            except Exception:
                response_body = e.response.text[:1000] if e.response is not None and e.response.text else None
                error_msg = str(e)
            raise ServiceNowAPIError(
                message=f"Failed to update task {sys_id}: {error_msg}",
                status_code=e.response.status_code if e.response is not None else 500,
                service_message=service_message,
                service_detail=service_detail,
                service_status=service_status,
                response_body=response_body,
            )
        except requests.exceptions.RequestException as e:
            logger.error(
                "ServiceNow update_task_record request exception: sys_id=%s error=%s",
                sys_id.strip(),
                str(e),
            )
            raise ServiceNowAPIError(
                message=f"Error calling ServiceNow API: {e}",
                status_code=503,
            )
    
    def get_journal_entries_from_case_details(self, ticket_number: str) -> List[Dict]:
        """
        Get journal entries using the getCaseDetails endpoint
        
        This endpoint returns additionalComments which contains journal entries.
        
        Args:
            ticket_number: Ticket number (e.g., "CS4539394M")
            
        Returns:
            List of journal entries
        """
        url = f"{self.base_url}/api/x_sitl_telco_sify/sifyexternalticketintegrationservices/getcasedetails"
        
        # The endpoint requires a POST with status in body
        payload = {
            "status": "ALL"  # or try "SUCCESS" or other values
        }
        
        try:
            response = requests.post(url, headers=self.headers, json=payload, params={'number': ticket_number}, timeout=30)
            
            if response.status_code != 200:
                return []
            
            response.raise_for_status()
            data = response.json()
            
            entries = []
            
            # Navigate through the response structure
            if 'result' in data:
                result = data['result']
                
                # Check if caseDetails exists
                if 'caseDetails' in result and isinstance(result['caseDetails'], list):
                    for case in result['caseDetails']:
                        # Check if this case matches our ticket number
                        if case.get('number') == ticket_number:
                            # Extract additionalComments
                            additional_comments = case.get('additionalComments', [])
                            if isinstance(additional_comments, list):
                                for comment in additional_comments:
                                    entries.append({
                                        'field': 'comments',
                                        'value': comment.get('remarks', ''),
                                        'created_by': comment.get('user', ''),
                                        'created_on': comment.get('datetime', '')
                                    })
            
            if entries:
                print(f"  Found {len(entries)} journal entries from getCaseDetails endpoint")
            return entries
            
        except Exception as e:
            print(f"  Warning: Could not get journal entries from getCaseDetails: {e}")
            return []
    
    def get_journal_entries_from_ticket_fields(self, sys_id: str) -> List[Dict]:
        """
        Get journal entries from ticket table fields (work_notes, comments, etc.)
        
        Some ServiceNow instances store journal entries directly in the ticket table
        as fields like work_notes, comments, work_notes_list, etc.
        
        Args:
            sys_id: Case SysID
            
        Returns:
            List of journal entries
        """
        url = f"{self.base_url}/api/now/table/x_sitl_telco_sify_sify_case"
        params = {
            'sysparm_query': f'sys_id={sys_id}',
            'sysparm_fields': 'sys_id,number,work_notes,comments,work_notes_list,comments_and_work_notes',
            'sysparm_display_value': 'true'
        }
        
        try:
            response = requests.get(url, headers=self.headers, params=params, timeout=30)
            response.raise_for_status()
            
            data = response.json()
            
            if 'result' in data and isinstance(data['result'], list) and len(data['result']) > 0:
                ticket = data['result'][0]
                entries = []
                
                import re
                
                # Extract work_notes if present
                work_notes = ticket.get('work_notes', '')
                comments = ticket.get('comments', '')
                
                # Pattern to parse: "MM/DD/YYYY HH:MM:SS AM/PM - Author (Type\nText"
                pattern = r'(\d{2}/\d{2}/\d{4}\s+\d{2}:\d{2}:\d{2}\s+(?:AM|PM))\s*-\s*([^(]+?)\s*\(([^)]+)\)\s*\n(.*?)(?=\d{2}/\d{2}/\d{4}\s+\d{2}:\d{2}:\d{2}\s+(?:AM|PM)|$)'
                
                # Parse work_notes field
                if work_notes:
                    matches = re.findall(pattern, work_notes, re.DOTALL)
                    if matches:
                        # Formatted entries found - parse them
                        for timestamp, author, entry_type, text in matches:
                            entries.append({
                                'field': 'work_notes',
                                'value': text.strip(),
                                'created_by': author.strip(),
                                'created_on': timestamp.strip()
                            })
                    else:
                        # Single unformatted entry
                        entries.append({
                            'field': 'work_notes',
                            'value': work_notes,
                            'created_by': ticket.get('sys_created_by', ''),
                            'created_on': ticket.get('sys_updated_on', ticket.get('sys_created_on', ''))
                        })
                
                # Parse comments field
                if comments:
                    matches = re.findall(pattern, comments, re.DOTALL)
                    if matches:
                        # Formatted entries found - parse them
                        for timestamp, author, entry_type, text in matches:
                            entries.append({
                                'field': 'comments',
                                'value': text.strip(),
                                'created_by': author.strip(),
                                'created_on': timestamp.strip()
                            })
                    else:
                        # Single unformatted entry
                        entries.append({
                            'field': 'comments',
                            'value': comments,
                            'created_by': ticket.get('sys_created_by', ''),
                            'created_on': ticket.get('sys_updated_on', ticket.get('sys_created_on', ''))
                        })
                
                # Extract work_notes_list if present (this might contain multiple entries)
                work_notes_list = ticket.get('work_notes_list', '')
                if work_notes_list:
                    # Parse work_notes_list format
                    # Format: MM/DD/YYYY HH:MM:SS AM/PM - Author (Type\nEntry text
                    import re
                    # Pattern: MM/DD/YYYY HH:MM:SS AM/PM - Author (Type\nEntry text
                    pattern = r'(\d{2}/\d{2}/\d{4}\s+\d{2}:\d{2}:\d{2}\s+(?:AM|PM))\s*-\s*([^(]+?)\s*\(([^)]+)\)\s*\n(.*?)(?=\d{2}/\d{2}/\d{4}\s+\d{2}:\d{2}:\d{2}\s+(?:AM|PM)|$)'
                    matches = re.findall(pattern, work_notes_list, re.DOTALL)
                    for timestamp, author, entry_type, text in matches:
                        entries.append({
                            'field': 'work_notes' if 'Work' in entry_type else 'comments',
                            'value': text.strip(),
                            'created_by': author.strip(),
                            'created_on': timestamp.strip()
                        })
                
                # Also parse work_notes and comments if they contain multiple entries
                # Parse work_notes field (may contain formatted entries)
                if work_notes and '\n' in work_notes and re.search(r'\d{2}/\d{2}/\d{4}', work_notes):
                    # It's formatted, parse it
                    pattern = r'(\d{2}/\d{2}/\d{4}\s+\d{2}:\d{2}:\d{2}\s+(?:AM|PM))\s*-\s*([^(]+?)\s*\(([^)]+)\)\s*\n(.*?)(?=\d{2}/\d{2}/\d{4}\s+\d{2}:\d{2}:\d{2}\s+(?:AM|PM)|$)'
                    matches = re.findall(pattern, work_notes, re.DOTALL)
                    # Clear the single entry we added, replace with parsed entries
                    entries = [e for e in entries if e.get('field') != 'work_notes' or e.get('created_by')]
                    for timestamp, author, entry_type, text in matches:
                        entries.append({
                            'field': 'work_notes',
                            'value': text.strip(),
                            'created_by': author.strip(),
                            'created_on': timestamp.strip()
                        })
                
                # Parse comments field (may contain formatted entries)
                if comments and '\n' in comments and re.search(r'\d{2}/\d{2}/\d{4}', comments):
                    # It's formatted, parse it
                    pattern = r'(\d{2}/\d{2}/\d{4}\s+\d{2}:\d{2}:\d{2}\s+(?:AM|PM))\s*-\s*([^(]+?)\s*\(([^)]+)\)\s*\n(.*?)(?=\d{2}/\d{2}/\d{2}\s+\d{2}:\d{2}:\d{2}\s+(?:AM|PM)|$)'
                    matches = re.findall(pattern, comments, re.DOTALL)
                    # Clear the single entry we added, replace with parsed entries
                    entries = [e for e in entries if e.get('field') != 'comments' or e.get('created_by')]
                    for timestamp, author, entry_type, text in matches:
                        entries.append({
                            'field': 'comments',
                            'value': text.strip(),
                            'created_by': author.strip(),
                            'created_on': timestamp.strip()
                        })
                
                if entries:
                    print(f"  Found {len(entries)} journal entries from ticket fields")
                return entries
            
            return []
            
        except Exception as e:
            print(f"  Warning: Could not get journal entries from ticket fields: {e}")
            return []
    
    def get_journal_entries_from_table(self, sys_id: str) -> List[Dict]:
        """
        Get journal entries using standard ServiceNow sys_journal_field table API
        
        This is an alternative method that uses the standard ServiceNow REST API
        table endpoint instead of the custom endpoint.
        
        Args:
            sys_id: Case SysID
            
        Returns:
            List of journal entries with structure:
            [
                {
                    "field": "work_notes" or "comments",
                    "value": "Journal entry text",
                    "created_by": "username",
                    "created_on": "timestamp"
                },
                ...
            ]
            
        Raises:
            requests.RequestException: If API call fails
        """
        url = f"{self.base_url}/api/now/table/sys_journal_field"
        # Use sysparm_query for filtering - element_id is the field that links to the ticket
        params = {
            'sysparm_fields': 'name,value,sys_created_by,sys_created_on,element_id',
            'sysparm_query': f'element_id={sys_id}',
            'sysparm_limit': '10000'  # Get all entries
        }
        
        try:
            response = requests.get(url, headers=self.headers, params=params, timeout=30)
            
            if response.status_code != 200:
                try:
                    error_data = response.json()
                    error_msg = error_data.get('message', error_data.get('error', {}).get('message', str(response.status_code)))
                except:
                    error_msg = response.text[:200] if response.text else str(response.status_code)
                
                if response.status_code == 404:
                    return []
                else:
                    # Don't raise exception, just return empty list and log
                    print(f"  Warning: API returned {response.status_code}: {error_msg}")
                    return []
            
            response.raise_for_status()
            data = response.json()
            
            # Standard ServiceNow table API returns: {"result": [{...}, {...}]}
            if 'result' in data and isinstance(data['result'], list):
                entries = []
                for record in data['result']:
                    # Handle both display_value format and direct value format
                    created_by = record.get('sys_created_by', '')
                    if isinstance(created_by, dict):
                        created_by = created_by.get('display_value', created_by.get('value', ''))
                    
                    created_on = record.get('sys_created_on', '')
                    if isinstance(created_on, dict):
                        created_on = created_on.get('display_value', created_on.get('value', ''))
                    
                    entries.append({
                        'field': record.get('name', 'work_notes'),  # name field contains 'work_notes' or 'comments'
                        'value': record.get('value', ''),
                        'created_by': str(created_by),
                        'created_on': str(created_on)
                    })
                
                if entries:
                    print(f"  Found {len(entries)} journal entries via table API")
                return entries
            
            return []
            
        except requests.exceptions.HTTPError as e:
            if e.response.status_code == 404:
                return []
            try:
                error_data = e.response.json()
                error_msg = error_data.get('message', error_data.get('error', {}).get('message', str(e)))
            except:
                error_msg = str(e)
            raise Exception(f"Failed to get journal entries from table for sys_id {sys_id}: {error_msg}")
        except requests.exceptions.RequestException as e:
            raise Exception(f"Error calling ServiceNow API: {e}")
    
    def get_journal_entries(self, sys_id: str) -> List[Dict]:
        """
        Get journal entries for a ticket using its SysID
        
        Args:
            sys_id: Case SysID
            
        Returns:
            List of journal entries with structure:
            [
                {
                    "field": "work_notes" or "comments",
                    "value": "Journal entry text",
                    "created_by": "username",
                    "created_on": "timestamp"
                },
                ...
            ]
            
        Raises:
            requests.RequestException: If API call fails
        """
        api_scope = os.getenv("SERVICENOW_JOURNAL_API_SCOPE", "sifyapis")
        url = f"{self.base_url}/api/x_sitl_telco_sify/{api_scope}/journalentries"
        params = {
            'sys_id': sys_id
            # Note: sysparm_fields is optional (allowEmptyValue: true in OpenAPI spec)
            # We don't specify it to get all fields: field, value, created_by, created_on
        }
        
        try:
            response = requests.get(url, headers=self.headers, params=params, timeout=30)
            
            # Check for errors and provide better error messages
            if response.status_code != 200:
                try:
                    error_data = response.json()
                    error_msg = error_data.get('message', error_data.get('error', {}).get('message', str(response.status_code)))
                except:
                    error_msg = response.text[:200] if response.text else str(response.status_code)
                
                if response.status_code == 404:
                    return []
                else:
                    raise Exception(
                        f"ServiceNow API error ({response.status_code}): {error_msg}\n"
                        f"URL: {response.url}"
                    )
            
            response.raise_for_status()
            data = response.json()
            
            # Response format: {"result": {...}} or {"result": [{...}, {...}]}
            if 'result' in data:
                result = data['result']
                
                # If single object, wrap in list
                if isinstance(result, dict):
                    return [result]
                elif isinstance(result, list):
                    return result
                else:
                    return []
            
            return []
            
        except requests.exceptions.HTTPError as e:
            if e.response.status_code == 404:
                return []
            # Try to get error details from response
            try:
                error_data = e.response.json()
                error_msg = error_data.get('message', error_data.get('error', {}).get('message', str(e)))
            except:
                error_msg = str(e)
            raise Exception(f"Failed to get journal entries for sys_id {sys_id}: {error_msg}")
        except requests.exceptions.RequestException as e:
            raise Exception(f"Error calling ServiceNow API: {e}")
    
    def get_ticket_journal_entries(self, ticket_number: str, use_table_api: bool = False) -> List[Dict]:
        """
        Convenience method to get journal entries directly from ticket number
        
        This method:
        1. Gets the Case SysID from ticket number
        2. Fetches journal entries using the SysID
        
        Args:
            ticket_number: Ticket number (e.g., "CS4539394M")
            use_table_api: If True, use standard table API instead of custom endpoint
            
        Returns:
            List of journal entries, or empty list if ticket not found
            
        Raises:
            requests.RequestException: If API call fails
        """
        sys_id = self.get_case_sys_id(ticket_number)
        
        if not sys_id:
            return []
        
        # Try multiple methods to get journal entries
        # 1. Custom endpoint
        # 2. Table API
        # 3. getCaseDetails endpoint (has additionalComments)
        # 4. Ticket fields
        
        if use_table_api:
            entries = self.get_journal_entries_from_table(sys_id)
            if not entries:
                entries = self.get_journal_entries_from_ticket_fields(sys_id)
            return entries
        else:
            try:
                return self.get_journal_entries(sys_id)
            except Exception as e:
                # If custom endpoint fails, try multiple fallback methods
                error_msg = str(e)
                if "400" in error_msg or "does not represent any resource" in error_msg or "404" in error_msg:
                    print(f"  Custom endpoint failed, trying alternative methods...")
                    
                    # Try getCaseDetails endpoint first (it has additionalComments)
                    entries = self.get_journal_entries_from_case_details(ticket_number)
                    if entries:
                        return entries
                    
                    # Try table API
                    entries = self.get_journal_entries_from_table(sys_id)
                    if entries:
                        return entries
                    
                    # Try ticket fields as last resort
                    print(f"  Trying ticket fields...")
                    entries = self.get_journal_entries_from_ticket_fields(sys_id)
                    return entries
                else:
                    raise
    
    def convert_journal_entries_to_csv_format(self, journal_entries: List[Dict], ticket_number: str) -> List[Dict]:
        """
        Convert ServiceNow journal entries to CSV format expected by TicketTemplateExtractor
        
        Args:
            journal_entries: List of journal entries from ServiceNow API
            ticket_number: Ticket number
            
        Returns:
            List of dictionaries in CSV format:
            [
                {
                    "ticket_id": "CS4539394M",
                    "timestamp": "2025-05-08 08:04:01",
                    "author": "ADMIN_415472",
                    "text": "Journal entry text..."
                },
                ...
            ]
        """
        csv_format = []
        
        for entry in journal_entries:
            csv_format.append({
                'ticket_id': ticket_number,
                'timestamp': entry.get('created_on', ''),
                'author': entry.get('created_by', ''),
                'text': entry.get('value', ''),
                'field': entry.get('field', 'work_notes')  # work_notes or comments
            })
        
        return csv_format


def main():
    """
    Example usage of ServiceNowClient
    """
    import sys
    
    if len(sys.argv) < 2:
        print("Usage: python servicenow_client.py <ticket_number>")
        print("Example: python servicenow_client.py CS4539394M")
        sys.exit(1)
    
    ticket_number = sys.argv[1]
    
    try:
        client = ServiceNowClient()
        
        print(f"Fetching journal entries for ticket: {ticket_number}")
        
        journal_entries = client.get_ticket_journal_entries(ticket_number)
        
        if not journal_entries:
            print(f"No journal entries found for ticket {ticket_number}")
            sys.exit(1)
        
        print(f"\nFound {len(journal_entries)} journal entries:\n")
        
        for i, entry in enumerate(journal_entries, 1):
            print(f"Entry {i}:")
            print(f"  Field: {entry.get('field', 'N/A')}")
            print(f"  Created by: {entry.get('created_by', 'N/A')}")
            print(f"  Created on: {entry.get('created_on', 'N/A')}")
            print(f"  Value: {entry.get('value', '')[:100]}...")
            print()
        
        # Convert to CSV format
        csv_format = client.convert_journal_entries_to_csv_format(journal_entries, ticket_number)
        print(f"\nConverted to CSV format: {len(csv_format)} entries")
        
    except Exception as e:
        print(f"Error: {e}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()

