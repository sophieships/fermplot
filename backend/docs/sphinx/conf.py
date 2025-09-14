# Configuration file for the Sphinx documentation builder.
#
# For the full list of built-in configuration values, see the documentation:
# https://www.sphinx-doc.org/en/master/usage/configuration.html

import os
import sys
from pathlib import Path

# Add the backend directory to Python path so we can import app modules
backend_dir = Path(__file__).parent.parent.parent
sys.path.insert(0, str(backend_dir))

# Set environment variables for database connection (documentation build)
os.environ.setdefault('DATABASE_URL', 'postgresql://localhost/fermplot_docs')

# Import models to ensure they're available for autodoc
try:
    from app.models import base, domain
except ImportError as e:
    print(f"Warning: Could not import models for documentation: {e}")
    print("This is expected if database is not available during docs build.")

# -- Project information -----------------------------------------------------
# https://www.sphinx-doc.org/en/master/usage/configuration.html#project-information

project = 'FermPlot Database'
copyright = '2025, FermPlot Team'
author = 'FermPlot Team'
release = '1.0.0'

# -- General configuration ---------------------------------------------------
# https://www.sphinx-doc.org/en/master/usage/configuration.html#general-configuration

extensions = [
    'sphinx.ext.autodoc',
    'sphinx.ext.viewcode',
    'sphinx.ext.napoleon',
    'sphinx.ext.intersphinx',
    'sphinx_autodoc_typehints',
]

templates_path = ['_templates']
exclude_patterns = ['_build', 'Thumbs.db', '.DS_Store']

# -- Options for HTML output -------------------------------------------------
# https://www.sphinx-doc.org/en/master/usage/configuration.html#options-for-html-output

html_theme = 'sphinx_rtd_theme'
html_static_path = ['_static']

# -- Extension configuration -------------------------------------------------

# autodoc options
autodoc_default_options = {
    'members': True,
    # Avoid duplicate empty attribute stubs; we document attributes via
    # Google-style "Attributes:" sections in class docstrings.
    'undoc-members': False,
    'show-inheritance': True,
    'special-members': '__init__',
    'exclude-members': '__weakref__, id, file_id, measurement_type_id, time_hours, '
                       'unit_id, quality, measurement_metadata, value_numeric, '
                       'value_text, value_json, binary_data, code, name, '
                       'description, default_unit_id, data_type, valid_range_min, '
                       'valid_range_max, metadata_schema, created_at, updated_at, '
                       'symbol, unit_type, conversion_factor, base_unit_id, '
                       'filename, file_size, status, upload_metadata'
}

# napoleon options for Google/NumPy style docstrings
napoleon_google_docstring = True
napoleon_numpy_docstring = True
napoleon_include_init_with_doc = False
napoleon_include_private_with_doc = False

# typehints configuration
typehints_fully_qualified = False
always_document_param_types = True

# intersphinx mapping for cross-references
intersphinx_mapping = {
    'python': ('https://docs.python.org/3', None),
    'sqlalchemy': ('https://docs.sqlalchemy.org/en/20/', None),
}
