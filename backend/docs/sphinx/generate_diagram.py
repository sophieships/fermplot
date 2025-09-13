#!/usr/bin/env python3
"""Generate ER diagram for the database schema using eralchemy."""

import os
import sys
from pathlib import Path

# Add the backend directory to Python path so we can import app modules
backend_dir = Path(__file__).parent.parent.parent
sys.path.insert(0, str(backend_dir))

# Set environment variables for database connection (documentation build)
os.environ.setdefault('DATABASE_URL', 'postgresql://localhost/fermplot_docs')

def generate_er_diagram():
    """Generate ER diagram from SQLAlchemy models using eralchemy."""
    try:
        # Prefer eralchemy2 if available; fallback to eralchemy
        try:
            from eralchemy2 import render_er
        except ImportError:
            from eralchemy import render_er
        from app.models.base import Base
        from app.models.domain import Unit, MeasurementType, UploadedFile, Measurement
        
        # Ensure all models are imported so they're in the metadata
        models = [Unit, MeasurementType, UploadedFile, Measurement]
        
        # Ensure _static directory exists
        output_file = Path(__file__).parent / "_static" / "schema-diagram.png"
        output_file.parent.mkdir(exist_ok=True)
        
        # Generate the diagram from SQLAlchemy metadata
        render_er(Base, str(output_file))
        
        print(f"✅ Generated professional ER diagram using eralchemy: {output_file}")
        return True
        
    except ImportError as e:
        print(f"❌ eralchemy/eralchemy2 not installed, falling back to PIL diagram")
        print(f"   Error: {e}")
        return generate_pil_diagram()
    except Exception as e:
        print(f"❌ eralchemy/eralchemy2 failed, falling back to PIL diagram")
        print(f"   Error: {e}")
        return generate_pil_diagram()

def generate_pil_diagram():
    """Generate a visual ER diagram using PIL as fallback."""
    try:
        from PIL import Image, ImageDraw, ImageFont
        from app.models.base import Base
        from app.models.domain import Unit, MeasurementType, UploadedFile, Measurement
        
        # Ensure all models are imported
        models = [Unit, MeasurementType, UploadedFile, Measurement]
        
        # Ensure _static directory exists
        output_file = Path(__file__).parent / "_static" / "schema-diagram.png"
        output_file.parent.mkdir(exist_ok=True)
        
        # Create a clean diagram with PIL
        img = Image.new('RGB', (1200, 800), color='#ffffff')
        draw = ImageDraw.Draw(img)
        
        # Try to load fonts, fallback to default
        try:
            title_font = ImageFont.truetype("/System/Library/Fonts/Helvetica.ttc", 18)
            header_font = ImageFont.truetype("/System/Library/Fonts/Helvetica.ttc", 14) 
            field_font = ImageFont.truetype("/System/Library/Fonts/Helvetica.ttc", 11)
        except:
            title_font = ImageFont.load_default()
            header_font = ImageFont.load_default()
            field_font = ImageFont.load_default()
        
        # Define colors
        bg_colors = {
            'units': '#e3f2fd',
            'measurement_types': '#f3e5f5', 
            'uploaded_files': '#e8f5e8',
            'measurements': '#fff3e0'
        }
        border_color = '#495057'
        header_color = '#343a40'
        pk_color = '#007bff'
        fk_color = '#28a745'
        text_color = '#212529'
        
        # Table definitions
        tables = {
            'units': {
                'pos': (50, 120),
                'fields': [
                    ('id', 'UUID', 'PK'),
                    ('symbol', 'VARCHAR(50)', ''),
                    ('name', 'VARCHAR(100)', ''),
                    ('conversion_factor', 'FLOAT', ''),
                    ('base_unit_id', 'UUID', 'FK → units.id'),
                ]
            },
            'measurement_types': {
                'pos': (420, 120),
                'fields': [
                    ('id', 'UUID', 'PK'),
                    ('code', 'VARCHAR(100)', ''),
                    ('display_name', 'VARCHAR(200)', ''),
                    ('data_type', 'VARCHAR(50)', ''),
                    ('default_unit_id', 'UUID', 'FK → units.id'),
                    ('metadata_schema', 'JSONB', ''),
                ]
            },
            'uploaded_files': {
                'pos': (50, 450),
                'fields': [
                    ('id', 'UUID', 'PK'),
                    ('filename', 'VARCHAR(255)', ''),
                    ('file_size', 'BIGINT', ''),
                    ('status', 'VARCHAR(50)', ''),
                    ('upload_metadata', 'JSONB', ''),
                ]
            },
            'measurements': {
                'pos': (420, 400),
                'fields': [
                    ('id', 'UUID', 'PK'),
                    ('file_id', 'UUID', 'FK → uploaded_files.id'),
                    ('measurement_type_id', 'UUID', 'FK → measurement_types.id'),
                    ('unit_id', 'UUID', 'FK → units.id'),
                    ('time_hours', 'FLOAT', ''),
                    ('value_numeric', 'FLOAT', ''),
                    ('value_text', 'TEXT', ''),
                    ('value_json', 'JSONB', ''),
                    ('measurement_metadata', 'JSONB', ''),
                ]
            }
        }
        
        # Draw title
        title_text = "FermPlot Database Schema"
        subtitle_text = "(Generated with PIL fallback renderer)"
        title_bbox = draw.textbbox((0, 0), title_text, font=title_font)
        title_width = title_bbox[2] - title_bbox[0]
        draw.text((600 - title_width//2, 20), title_text, fill=header_color, font=title_font)
        
        subtitle_bbox = draw.textbbox((0, 0), subtitle_text, font=field_font)
        subtitle_width = subtitle_bbox[2] - subtitle_bbox[0]
        draw.text((600 - subtitle_width//2, 50), subtitle_text, fill='#6c757d', font=field_font)
        
        # Store table rectangles for relationship drawing
        table_rects = {}
        
        # Draw tables
        for table_name, table_info in tables.items():
            x, y = table_info['pos']
            fields = table_info['fields']
            
            # Calculate dimensions
            max_field_width = max(len(f"{field[0]} {field[1]}") for field in fields) * 8
            table_width = max(max_field_width + 50, len(table_name) * 12 + 40)
            row_height = 24
            header_height = 40
            total_height = header_height + len(fields) * row_height
            
            # Store rectangle for relationship lines
            table_rects[table_name] = (x, y, x + table_width, y + total_height)
            
            # Draw table background
            draw.rectangle([x, y, x + table_width, y + total_height], 
                         fill=bg_colors[table_name], outline=border_color, width=2)
            
            # Draw header
            draw.rectangle([x, y, x + table_width, y + header_height],
                         fill=header_color, outline=border_color, width=2)
            
            # Draw table name
            table_bbox = draw.textbbox((0, 0), table_name.upper(), font=header_font)
            table_text_width = table_bbox[2] - table_bbox[0]
            draw.text((x + table_width//2 - table_text_width//2, y + header_height//2 - 8), 
                     table_name.upper(), fill='white', font=header_font)
            
            # Draw fields
            for i, (field_name, field_type, constraint) in enumerate(fields):
                field_y = y + header_height + i * row_height
                
                # Alternate row colors
                if i % 2 == 1:
                    draw.rectangle([x + 1, field_y, x + table_width - 1, field_y + row_height],
                                 fill='rgba(255,255,255,0.3)', outline=None)
                
                # Determine colors and prefix based on constraint
                if constraint == 'PK':
                    color = pk_color
                    prefix = "🔑 "
                    display_type = field_type
                elif constraint.startswith('FK'):
                    color = fk_color 
                    prefix = "🔗 "
                    display_type = constraint
                else:
                    color = text_color
                    prefix = "   "
                    display_type = field_type
                
                # Draw field name
                field_text = f"{prefix}{field_name}"
                draw.text((x + 10, field_y + row_height//2 - 6), field_text, 
                         fill=color, font=field_font)
                
                # Draw field type/constraint (right-aligned)
                type_bbox = draw.textbbox((0, 0), display_type, font=field_font)
                type_width = type_bbox[2] - type_bbox[0]
                draw.text((x + table_width - type_width - 10, field_y + row_height//2 - 6), 
                         display_type, fill='#6c757d', font=field_font)
        
        # Draw relationship lines
        relationships = [
            ('units', 'measurement_types'),
            ('units', 'measurements'), 
            ('measurement_types', 'measurements'),
            ('uploaded_files', 'measurements')
        ]
        
        for from_table, to_table in relationships:
            from_rect = table_rects[from_table]
            to_rect = table_rects[to_table]
            
            # Calculate connection points
            from_x = (from_rect[0] + from_rect[2]) // 2
            from_y = (from_rect[1] + from_rect[3]) // 2
            to_x = (to_rect[0] + to_rect[2]) // 2  
            to_y = (to_rect[1] + to_rect[3]) // 2
            
            # Draw relationship line
            draw.line([from_x, from_y, to_x, to_y], fill='#6c757d', width=2)
            
            # Draw arrow head
            import math
            angle = math.atan2(to_y - from_y, to_x - from_x)
            arrow_length = 12
            arrow_angle = math.pi / 6
            
            arrow_x1 = to_x - arrow_length * math.cos(angle - arrow_angle)
            arrow_y1 = to_y - arrow_length * math.sin(angle - arrow_angle)
            arrow_x2 = to_x - arrow_length * math.cos(angle + arrow_angle)
            arrow_y2 = to_y - arrow_length * math.sin(angle + arrow_angle)
            
            draw.polygon([to_x, to_y, arrow_x1, arrow_y1, arrow_x2, arrow_y2], 
                        fill='#6c757d')
        
        # Save the image
        img.save(output_file, 'PNG', dpi=(150, 150))
        print(f"✅ Generated attractive PIL fallback diagram: {output_file}")
        return True
        
    except ImportError as e:
        print(f"❌ PIL not available, falling back to text diagram")
        print(f"   Error: {e}")
        return generate_text_diagram()
    except Exception as e:
        print(f"❌ PIL diagram failed, falling back to text diagram")  
        print(f"   Error: {e}")
        return generate_text_diagram()

def generate_text_diagram():
    """Generate a pure text representation as final fallback."""
    try:
        # Ensure _static directory exists
        output_dir = Path(__file__).parent / "_static"
        output_dir.mkdir(exist_ok=True)
        
        # Create text diagram
        text_content = """
FermPlot Database Schema
========================

┌─────────────────────────────────────────────────────────────────────────┐
│                            FERMPLOT DATABASE SCHEMA                     │
└─────────────────────────────────────────────────────────────────────────┘

┌─────────────────────────┐    ┌─────────────────────────────────────────┐
│         UNITS           │    │           MEASUREMENT_TYPES             │
├─────────────────────────┤    ├─────────────────────────────────────────┤
│ 🔑 id (UUID)           │    │ 🔑 id (UUID)                           │
│    symbol (VARCHAR)     │    │    code (VARCHAR)                       │
│    name (VARCHAR)       │    │    display_name (VARCHAR)               │
│    conversion_factor    │    │    data_type (VARCHAR)                  │
│ 🔗 base_unit_id        │──┐ │ 🔗 default_unit_id ──────────────────┐ │
└─────────────────────────┘  │ └─────────────────────────────────────────┘ │
            ▲                │                   │                         │
            │                └───────────────────┘                         │
            │                                                              │
┌─────────────────────────┐                    │                         │
│     UPLOADED_FILES      │                    │                         │
├─────────────────────────┤                    ▼                         │
│ 🔑 id (UUID)           │        ┌─────────────────────────────────────┴──┐
│    filename (VARCHAR)   │        │             MEASUREMENTS               │
│    file_size (BIGINT)   │        ├────────────────────────────────────────┤
│    status (VARCHAR)     │        │ 🔑 id (UUID)                          │
│    upload_metadata      │        │ 🔗 file_id ──────────────┐            │
└─────────────────────────┘        │ 🔗 measurement_type_id ──────────────┐ │
            │                      │ 🔗 unit_id ─────────────────────────┼─┘
            │                      │    time_hours (FLOAT)                │
            └──────────────────────┤    value_numeric (FLOAT)             │
                                   │    value_text (TEXT)                 │
                                   │    value_json (JSONB)                │
                                   │    measurement_metadata (JSONB)      │
                                   └──────────────────────────────────────┘

KEY RELATIONSHIPS:
==================
• units.id ←── measurement_types.default_unit_id (many measurement types per unit)
• units.id ←── measurements.unit_id (many measurements per unit)  
• measurement_types.id ←── measurements.measurement_type_id (many measurements per type)
• uploaded_files.id ←── measurements.file_id (many measurements per file)
• units.id ←── units.base_unit_id (self-referential for unit conversions)

SCHEMA SUMMARY:
===============
This flexible schema supports bioprocess time-series data with:
• Standardized units and conversions
• Flexible measurement types with validation  
• File upload tracking and processing
• Rich metadata support via JSONB columns
• Multiple value types (numeric, text, JSON, binary)
"""
        
        # Save as both .txt and create a simple HTML version for web display
        text_file = output_dir / "schema-diagram.txt"
        with open(text_file, 'w', encoding='utf-8') as f:
            f.write(text_content)
            
        # Also create a simple HTML version that can be displayed
        html_content = f"""
<!DOCTYPE html>
<html>
<head>
    <title>FermPlot Database Schema</title>
    <style>
        body {{ font-family: 'Courier New', monospace; background: white; padding: 20px; }}
        pre {{ font-size: 12px; line-height: 1.4; color: #333; }}
    </style>
</head>
<body>
    <pre>{text_content.strip()}</pre>
</body>
</html>
"""
        html_file = output_dir / "schema-diagram.html" 
        with open(html_file, 'w', encoding='utf-8') as f:
            f.write(html_content)
            
        print(f"✅ Generated text fallback diagram: {text_file}")
        print(f"✅ Generated HTML fallback diagram: {html_file}")
        return True
        
    except Exception as e:
        print(f"❌ Text diagram generation failed: {e}")
        return False

if __name__ == "__main__":
    success = generate_er_diagram()
    sys.exit(0 if success else 1)