"""
Template Sequence Encoder
Converts tickets with journal entries into sequences of template IDs
"""
import re
from typing import List, Dict, Tuple, Optional
from collections import Counter
import numpy as np
from dataclasses import dataclass

# Import based on environment - use direct imports in Docker, package imports locally
try:
    from models import (
        SpellTemplate, EncodedTicket, SequenceStep, 
        ExtractedVariable, VariableRole
    )
except ImportError:
    # Fallback for local development
    from .models import (
        SpellTemplate, EncodedTicket, SequenceStep, 
        ExtractedVariable, VariableRole
    )


class TemplateSequenceEncoder:
    """
    Convert journal entries to sequences of template IDs for second-pass LCS
    """
    
    def __init__(self, templates: List[SpellTemplate]):
        self.templates = {t.id: t for t in templates}
        self.template_patterns = self._compile_patterns(templates)
        
    def _compile_patterns(self, templates: List[SpellTemplate]) -> Dict[str, re.Pattern]:
        """
        Convert template patterns to regex for matching
        Variables become capture groups with more restrictive matching
        """
        compiled = {}
        
        for template in templates:
            # Convert pattern like "Restarted {service} on {server}"
            # to regex like "Restarted ([^}]+) on ([^}]+)"
            pattern = template.pattern
            var_names = []
            
            # Find all {variable} placeholders
            for match in re.finditer(r'\{(\w+)\}', pattern):
                var_names.append(match.group(1))
            
            # Escape special regex chars except our placeholders
            regex_pattern = re.escape(pattern)
            
            # Replace escaped placeholders with more restrictive capture groups
            # Use [^}]+ to match until next } or end, but allow spaces and common chars
            # For patterns with separators like "on" or "by", be more restrictive
            for var_name in var_names:
                escaped_placeholder = re.escape('{' + var_name + '}')
                # Use non-greedy match but restrict to reasonable length (max 500 chars per variable)
                # and don't match across major punctuation boundaries
                regex_pattern = regex_pattern.replace(
                    escaped_placeholder, 
                    f'(?P<{var_name}>.{{1,500}}?)'
                )
            
            # Add anchors for full match
            regex_pattern = f'^{regex_pattern}$'
            
            try:
                compiled[template.id] = {
                    'pattern': re.compile(regex_pattern, re.IGNORECASE | re.DOTALL),
                    'var_names': var_names,
                    'original_pattern': pattern
                }
            except re.error as e:
                print(f"Warning: Could not compile pattern for {template.id}: {e}")
                
        return compiled
    
    def match_entry_to_template(self, entry_text: str) -> Optional[Dict]:
        """
        Match a journal entry to a template
        Returns template_id and extracted variables if match found
        """
        entry_text = entry_text.strip()
        
        if not entry_text:
            return None
        
        best_match = None
        best_specificity = 0
        
        for template_id, pattern_info in self.template_patterns.items():
            pattern = pattern_info['pattern']
            original_pattern = pattern_info.get('original_pattern', '')
            match = pattern.match(entry_text)
            
            if match:
                extracted_vars = match.groupdict()
                
                # Validate extracted variables
                if not self._validate_match(original_pattern, extracted_vars, entry_text):
                    continue
                
                # Calculate specificity (prefer templates with more literal text)
                template = self.templates[template_id]
                literal_chars = len(re.sub(r'\{[^}]+\}', '', template.pattern))
                specificity = literal_chars / max(len(template.pattern), 1)
                
                # Require minimum specificity (at least 10% literal text)
                if specificity < 0.1:
                    continue
                
                # Boost specificity for templates with more specific command patterns
                # Count the number of literal words before the first variable
                pattern_parts = template.pattern.split('{')
                if pattern_parts:
                    first_part = pattern_parts[0].strip()
                    # Count words in the prefix (more words = more specific)
                    prefix_words = len(first_part.split())
                    # Boost: add 0.1 for each word beyond the first 2 words
                    if prefix_words > 2:
                        specificity += min(0.1 * (prefix_words - 2), 0.3)  # Max boost of 0.3
                
                # Prefer templates that are NOT the generic TMPL_016
                # TMPL_016 is too generic and should only be used as fallback
                if template_id == "TMPL_016" and best_match is not None:
                    # Only use TMPL_016 if no other template matched
                    continue
                
                if specificity > best_specificity:
                    best_specificity = specificity
                    
                    best_match = {
                        'template_id': template_id,
                        'template_pattern': template.pattern,
                        'extracted_variables': extracted_vars,
                        'specificity': specificity
                    }
        
        return best_match
    
    def _validate_match(self, pattern: str, extracted_vars: Dict[str, str], entry_text: str) -> bool:
        """
        Validate that extracted variables make sense for the pattern
        
        Args:
            pattern: Original template pattern
            extracted_vars: Extracted variable values
            entry_text: Original entry text
        
        Returns:
            True if match seems valid, False otherwise
        """
        pattern_lower = pattern.lower()
        entry_lower = entry_text.lower()
        
        # Check that variables are not empty
        for var_name, var_value in extracted_vars.items():
            if not var_value or not var_value.strip():
                return False
            
            # Check that variable value is not too long (likely wrong match)
            # Most variables should be reasonable length
            # For patterns with low specificity (few literal chars), be stricter
            literal_chars = len(re.sub(r'\{[^}]+\}', '', pattern))
            max_var_length = 200 if literal_chars < 10 else 500
            
            if len(var_value) > max_var_length:
                return False
            
            # Check for obviously wrong matches - if variable contains newlines or excessive spaces
            if '\n' in var_value and len(var_value.split('\n')) > 5:
                return False
            
            # Check that variables don't contain the separator words (on, by, etc.)
            # This indicates the regex matched incorrectly
            var_lower = var_value.lower()
            if ' on ' in pattern_lower and ' on ' in var_lower:
                # Variable shouldn't contain "on" if pattern has "on" as separator
                # Allow if it's a single word like "onboarding" but not "something on something"
                if ' on ' in var_lower and len(var_value.split(' on ')) > 1:
                    return False
            
            if ' by ' in pattern_lower and ' by ' in var_lower:
                # Variable shouldn't contain "by" if pattern has "by" as separator
                if ' by ' in var_lower and len(var_value.split(' by ')) > 1:
                    return False
        
        # Validate pattern structure for common patterns
        pattern_lower = pattern.lower()
        entry_lower = entry_text.lower()
        
        # For patterns with " on " and " by " (like "{x} on {y} by {z}")
        if ' on ' in pattern_lower and ' by ' in pattern_lower:
            # Split pattern to understand structure
            pattern_before_on = pattern_lower.split(' on ')[0]
            pattern_after_on_before_by = pattern_lower.split(' on ')[1].split(' by ')[0]
            pattern_after_by = pattern_lower.split(' by ')[1]
            
            # Find positions in actual text
            on_pos = entry_lower.find(' on ')
            by_pos = entry_lower.find(' by ')
            
            if on_pos == -1 or by_pos == -1:
                return False
            
            # Verify order: "on" must come before "by"
            if on_pos >= by_pos:
                return False
            
            # Verify that variables are in correct positions
            # First variable should end before "on"
            # Second variable should be between "on" and "by"
            # Third variable should be after "by"
            
            # Get variable names in order
            var_names = []
            for match in re.finditer(r'\{(\w+)\}', pattern):
                var_names.append(match.group(1))
            
            if len(var_names) >= 3:
                # Check that variables appear in correct order
                first_var = extracted_vars.get(var_names[0], '')
                second_var = extracted_vars.get(var_names[1], '')
                third_var = extracted_vars.get(var_names[2], '')
                
                # Find positions of variables in text
                first_var_start = entry_lower.find(first_var.lower())
                first_var_end = first_var_start + len(first_var) if first_var_start != -1 else -1
                
                second_var_start = entry_lower.find(second_var.lower(), on_pos)
                second_var_end = second_var_start + len(second_var) if second_var_start != -1 else -1
                
                third_var_start = entry_lower.find(third_var.lower(), by_pos)
                
                # Validate structure:
                # 1. First variable should start near the beginning (within first 50 chars for patterns starting with variable)
                if pattern.startswith('{'):
                    if first_var_start > 50:
                        return False
                else:
                    # If pattern has literal text before first variable, check it matches
                    literal_before = pattern.split('{')[0].strip()
                    if literal_before and not entry_lower.startswith(literal_before.lower()):
                        return False
                
                # 2. First variable should end before or at "on"
                if first_var_end == -1 or first_var_end > on_pos + 20:
                    return False
                
                # 3. "on" should appear right after first variable (within reasonable distance)
                if on_pos - first_var_end > 20:
                    return False
                
                # 4. Second variable should start after "on" and before "by"
                if second_var_start == -1 or second_var_start < on_pos + 3 or second_var_start > by_pos + 20:
                    return False
                
                # 5. Second variable should end before or at "by"
                if second_var_end == -1 or second_var_end > by_pos + 20:
                    return False
                
                # 6. "by" should appear right after second variable
                if by_pos - second_var_end > 20:
                    return False
                
                # 7. Third variable should start after "by"
                if third_var_start == -1 or third_var_start < by_pos + 3:
                    return False
                
                # 8. Verify the text structure: should be able to reconstruct pattern
                # Check that "on" appears between first and second variable
                if first_var_end > on_pos or on_pos > second_var_start:
                    return False
                
                # Check that "by" appears between second and third variable
                if second_var_end > by_pos or by_pos > third_var_start:
                    return False
        
        # For patterns with just " on " (like "{x} on {y}")
        elif ' on ' in pattern_lower:
            on_pos = entry_lower.find(' on ')
            if on_pos == -1:
                return False
            
            var_names = []
            for match in re.finditer(r'\{(\w+)\}', pattern):
                var_names.append(match.group(1))
            
            if len(var_names) >= 2:
                first_var = extracted_vars.get(var_names[0], '')
                second_var = extracted_vars.get(var_names[1], '')
                
                # First variable should end before "on"
                first_var_end = entry_lower.find(first_var.lower()) + len(first_var)
                if first_var_end > on_pos + 10:
                    return False
                
                # Second variable should be after "on"
                second_var_start = entry_lower.find(second_var.lower(), on_pos)
                if second_var_start == -1 or second_var_start < on_pos:
                    return False
        
        # For patterns with just " by " (like "{x} by {y}")
        elif ' by ' in pattern_lower:
            by_pos = entry_lower.find(' by ')
            if by_pos == -1:
                return False
            
            var_names = []
            for match in re.finditer(r'\{(\w+)\}', pattern):
                var_names.append(match.group(1))
            
            if len(var_names) >= 2:
                first_var = extracted_vars.get(var_names[0], '')
                second_var = extracted_vars.get(var_names[1], '')
                
                # First variable should end before "by"
                first_var_end = entry_lower.find(first_var.lower()) + len(first_var)
                if first_var_end > by_pos + 10:
                    return False
                
                # Second variable should be after "by"
                second_var_start = entry_lower.find(second_var.lower(), by_pos)
                if second_var_start == -1 or second_var_start < by_pos:
                    return False
        
        # Additional check: if pattern has very few literal characters, be more strict
        literal_chars = len(re.sub(r'\{[^}]+\}', '', pattern))
        if literal_chars < 3:  # Very few literal characters
            # Require that extracted values are reasonable
            for var_name, var_value in extracted_vars.items():
                # Values should not be extremely long
                if len(var_value) > 200:
                    return False
        
        return True
    
    def encode_ticket(self, ticket: Dict) -> EncodedTicket:
        """
        Convert a ticket's journal entries into a sequence of template steps
        
        Expected ticket format:
        {
            'id': 'INC0012345',
            'journal_entries': [
                {'text': '...', 'timestamp': '2024-01-15T10:30:00', 'author': 'john.doe'},
                ...
            ],
            'resolved': True,
            'resolution_time': 45,  # minutes
            'category': 'database'
        }
        """
        journal_entries = ticket.get('journal_entries', [])
        
        # Sort by timestamp
        sorted_entries = sorted(
            journal_entries, 
            key=lambda x: x.get('timestamp', '0')
        )
        
        sequence = []
        
        for entry in sorted_entries:
            match = self.match_entry_to_template(entry.get('text', ''))
            
            if match:
                step = SequenceStep(
                    template_id=match['template_id'],
                    template_pattern=match['template_pattern'],
                    variables=match['extracted_variables'],
                    timestamp=entry.get('timestamp'),
                    author_type=self._classify_author(entry.get('author', ''))
                )
                sequence.append(step)
        
        # Create sequence string for second-pass LCS
        sequence_string = self._to_sequence_string(sequence)
        
        return EncodedTicket(
            ticket_id=ticket.get('id', ''),
            sequence=sequence,
            sequence_string=sequence_string,
            resolution_success=ticket.get('resolved', False),
            resolution_time_minutes=ticket.get('resolution_time'),
            category=ticket.get('category', '')
        )
    
    def encode_tickets(self, tickets: List[Dict]) -> List[EncodedTicket]:
        """Encode multiple tickets"""
        return [self.encode_ticket(t) for t in tickets]
    
    def _to_sequence_string(self, 
                           sequence: List[SequenceStep], 
                           include_var_signature: bool = True) -> str:
        """
        Convert sequence to string format for second-pass LCS
        
        Options:
        - Simple: "TMPL_01 → TMPL_05 → TMPL_12"
        - With signatures: "TMPL_01[server:host,error:code] → TMPL_05[cache:type]"
        """
        if not include_var_signature:
            return " → ".join([s.template_id for s in sequence])
        
        parts = []
        for step in sequence:
            var_sig = self._create_variable_signature(step.variables)
            if var_sig:
                parts.append(f"{step.template_id}[{var_sig}]")
            else:
                parts.append(step.template_id)
        
        return " → ".join(parts)
    
    def _create_variable_signature(self, variables: Dict[str, str]) -> str:
        """
        Create a type-based signature of variables
        Helps LCS find patterns with similar variable structures
        """
        if not variables:
            return ""
            
        var_types = []
        for var_name, var_value in sorted(variables.items()):
            var_type = self._infer_variable_type(var_value)
            var_types.append(f"{var_name}:{var_type}")
        
        return ",".join(var_types)
    
    def _infer_variable_type(self, value: str) -> str:
        """Infer the type of a variable value"""
        if not value:
            return "empty"
        
        # Check patterns
        patterns = {
            'ip': r'^\d{1,3}\.\d{1,3}\.\d{1,3}\.\d{1,3}$',
            'host': r'^[a-zA-Z][\w-]*\.[\w.-]+$',
            'error_code': r'^(ORA|ERR|ERROR|0x)[A-Z0-9-]+$',
            'percentage': r'^\d+(\.\d+)?%$',
            'size': r'^\d+\s*(GB|MB|KB|TB|B)$',
            'duration': r'^\d+\s*(ms|sec|min|hour|day)s?$',
            'ticket_id': r'^(INC|CHG|PRB|REQ)\d+$',
            'status': r'^(running|stopped|failed|active|inactive|pending|completed)$',
            'number': r'^\d+(\.\d+)?$',
        }
        
        for type_name, pattern in patterns.items():
            if re.match(pattern, value, re.IGNORECASE):
                return type_name
        
        # Default classification by length
        if len(value) < 10:
            return "short"
        elif len(value) < 50:
            return "medium"
        else:
            return "long"
    
    def _classify_author(self, author: str) -> str:
        """Classify if author is human or automated"""
        automated_indicators = [
            'system', 'automation', 'bot', 'monitor', 'alert',
            'scheduler', 'cron', 'integration', 'api', 'service'
        ]
        
        author_lower = author.lower()
        for indicator in automated_indicators:
            if indicator in author_lower:
                return "automated"
        
        return "human"


class VariableStatisticsCalculator:
    """Calculate statistics for variables across encoded tickets"""
    
    def __init__(self, templates: List[SpellTemplate], encoded_tickets: List[EncodedTicket]):
        self.templates = {t.id: t for t in templates}
        self.encoded_tickets = encoded_tickets
    
    def calculate_statistics(self, template_id: str) -> Dict[str, Dict]:
        """
        Calculate statistics for all variables in a template
        """
        template = self.templates.get(template_id)
        if not template:
            return {}
        
        # Collect all variable values from matching ticket steps
        var_values = {var_name: [] for var_name in template.variables.keys()}
        var_outcomes = {var_name: [] for var_name in template.variables.keys()}
        
        for ticket in self.encoded_tickets:
            for step in ticket.sequence:
                if step.template_id == template_id:
                    for var_name, var_value in step.variables.items():
                        if var_name in var_values:
                            var_values[var_name].append(var_value)
                            var_outcomes[var_name].append(ticket.resolution_success)
        
        # Calculate statistics for each variable
        stats = {}
        for var_name in template.variables.keys():
            values = var_values[var_name]
            outcomes = var_outcomes[var_name]
            
            if not values:
                stats[var_name] = self._empty_stats()
                continue
            
            unique_values = list(set(values))
            value_counts = Counter(values)
            
            stats[var_name] = {
                'unique_count': len(unique_values),
                'total_count': len(values),
                'samples': unique_values[:10],
                'entropy': self._calculate_entropy(value_counts),
                'success_correlation': self._calculate_success_correlation(
                    values, outcomes
                ),
                'top_values': value_counts.most_common(5),
                'template_id': template_id
            }
        
        return stats
    
    def _empty_stats(self) -> Dict:
        return {
            'unique_count': 0,
            'total_count': 0,
            'samples': [],
            'entropy': 0.0,
            'success_correlation': 0.0,
            'top_values': []
        }
    
    def _calculate_entropy(self, value_counts: Counter) -> float:
        """Calculate Shannon entropy of value distribution"""
        total = sum(value_counts.values())
        if total == 0:
            return 0.0
        
        entropy = 0.0
        for count in value_counts.values():
            if count > 0:
                p = count / total
                entropy -= p * np.log2(p)
        
        return entropy
    
    def _calculate_success_correlation(self, 
                                       values: List[str], 
                                       outcomes: List[bool]) -> float:
        """
        Calculate how much variable values correlate with success outcomes
        Uses mutual information approximation
        """
        if len(values) < 10 or len(set(values)) < 2:
            return 0.0
        
        # Group outcomes by value
        value_outcomes = {}
        for val, outcome in zip(values, outcomes):
            if val not in value_outcomes:
                value_outcomes[val] = []
            value_outcomes[val].append(outcome)
        
        # Calculate variance in success rates across values
        success_rates = []
        for outcomes_list in value_outcomes.values():
            if len(outcomes_list) >= 3:  # Minimum samples
                success_rates.append(sum(outcomes_list) / len(outcomes_list))
        
        if len(success_rates) < 2:
            return 0.0
        
        # High variance = high correlation with outcomes
        variance = np.var(success_rates)
        
        # Normalize to 0-1 range (max variance for binary outcomes is 0.25)
        return min(variance / 0.25, 1.0)


class TemplatePatternMatcher:
    """
    Alternative matcher using similarity-based matching
    for when exact pattern matching fails
    """
    
    def __init__(self, templates: List[SpellTemplate]):
        self.templates = templates
        self._build_index()
    
    def _build_index(self):
        """Build index for fast similarity matching"""
        from collections import defaultdict
        
        # Index by first significant word
        self.word_index = defaultdict(list)
        
        for template in self.templates:
            # Extract significant words from pattern
            words = self._extract_significant_words(template.pattern)
            for word in words[:3]:  # Index by first 3 words
                self.word_index[word.lower()].append(template)
    
    def _extract_significant_words(self, text: str) -> List[str]:
        """Extract significant words (not variables, not stopwords)"""
        # Remove variable placeholders
        text = re.sub(r'\{[^}]+\}', ' ', text)
        
        # Tokenize
        words = re.findall(r'\b\w+\b', text)
        
        # Filter stopwords
        stopwords = {'the', 'a', 'an', 'is', 'was', 'were', 'been', 'to', 'for', 'on', 'in', 'at'}
        
        return [w for w in words if w.lower() not in stopwords and len(w) > 2]
    
    def find_best_match(self, entry_text: str, threshold: float = 0.6) -> Optional[Dict]:
        """
        Find best matching template using similarity
        """
        entry_words = set(self._extract_significant_words(entry_text))
        
        if not entry_words:
            return None
        
        # Get candidate templates
        candidates = set()
        for word in entry_words:
            candidates.update(self.word_index.get(word.lower(), []))
        
        if not candidates:
            # Fallback: check all templates
            candidates = self.templates
        
        best_match = None
        best_score = threshold
        
        for template in candidates:
            template_words = set(self._extract_significant_words(template.pattern))
            
            if not template_words:
                continue
            
            # Jaccard similarity
            intersection = len(entry_words & template_words)
            union = len(entry_words | template_words)
            similarity = intersection / union if union > 0 else 0
            
            if similarity > best_score:
                best_score = similarity
                best_match = {
                    'template_id': template.id,
                    'template_pattern': template.pattern,
                    'similarity': similarity
                }
        
        return best_match
