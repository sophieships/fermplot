# Architecture Review Files

This folder contains 20 essential files needed for an architectural review of the FermPlot redesign project.

## How to Use

1. **Start with**: `ARCHITECTURAL_REVIEW_PROMPT.md` - This contains the full context and specific questions for the review
2. **Reference**: `FULL_PROJECT_STRUCTURE.txt` - Shows the complete file tree for context about files not included
3. **Key Areas**: The included files represent core patterns that are repeated throughout the codebase

## What's Included (20 files)

### Configuration (4 files)
- Root configuration files that define the project setup

### Core Architecture (7 files)
- Main application structure and routing
- Theme implementation
- Navigation patterns

### Feature Example (3 files)
- Complete analytics feature showing our feature architecture pattern
- Other features (team, reports, etc.) follow the same pattern

### Documentation (2 files)
- Theme implementation guide
- Future database architecture plan

### Project Context (1 file)
- Full project structure showing all files

## What's NOT Included

To keep the review focused, we've omitted:
- **19 UI components** - All follow the same pattern as the included button example
- **6 other features** - All follow the same pattern as analytics
- **7 dashboard pages** - All similar to the included analytics page
- **Mock data files** - Large JSON files not critical for architecture review
- **Image assets** - Not relevant for architecture

## Key Points for Review

The included files represent patterns that are repeated throughout the codebase:
- Each feature module follows the analytics pattern
- All UI components follow the button pattern (CVA + Tailwind)
- All pages follow the analytics page pattern (Server Components)

The folder is self-contained and ready for architectural review.