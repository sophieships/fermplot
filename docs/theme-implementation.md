# Theme Implementation Guide

## Overview

This document describes the comprehensive light and dark mode implementation in the fermPlot application. The theme system provides users with attractive light and dark modes, along with automatic system theme detection, all controlled through an intuitive settings interface.

## Features

- **Light Mode**: Clean, bright interface optimized for well-lit environments
- **Dark Mode**: Easy-on-the-eyes dark interface for low-light environments  
- **System Mode**: Automatically follows the user's operating system preference
- **Settings Integration**: Theme controls are seamlessly integrated into the application's settings modal
- **Header Quick Toggle**: Quick theme switching via a button in the application header
- **Smooth Transitions**: Elegant transitions between themes (can be disabled for better performance)
- **Persistent State**: Theme preference is remembered across browser sessions

## Technical Implementation

### Core Dependencies

The theme system is built using the following key packages:

- `next-themes` (v0.4.6): Provides theme management and system detection
- `@tabler/icons-react`: Theme-related icons (sun, moon, desktop)
- Tailwind CSS v4: Handles theme-specific styling with CSS custom properties

### Component Structure

```
src/components/
├── theme-provider.tsx      # Theme context provider wrapper
├── theme-toggle.tsx        # Theme selection components
└── modals/
    └── settings-modal.tsx  # Settings modal with theme controls
```

### File Details

#### 1. Theme Provider (`src/components/theme-provider.tsx`)

Wraps the application with `next-themes` provider to enable theme management throughout the component tree.

**Features:**
- Client-side only rendering to prevent hydration issues
- Type-safe wrapper around next-themes

#### 2. Theme Toggle Components (`src/components/theme-toggle.tsx`)

Contains two main components:

**`ThemeToggle`**: Full theme selection interface
- Three-option toggle group (Light, Dark, System)
- Visual icons for each theme option
- Used in the settings modal for complete theme control

**`ThemeToggleButton`**: Quick toggle button
- Simple light/dark toggle (excludes system option for simplicity)
- Used in the application header for quick access
- Shows appropriate icon based on current theme

#### 3. Settings Modal (`src/components/modals/settings-modal.tsx`)

Enhanced with theme controls:
- Dedicated "Appearance" section
- Integrates the full `ThemeToggle` component
- Organized layout with separators and descriptions

#### 4. Root Layout (`src/app/layout.tsx`)

Configured with theme support:
- `ThemeProvider` wraps the entire application
- `suppressHydrationWarning` prevents server/client mismatch warnings
- Default theme set to "system" for automatic detection

#### 5. Site Header (`src/components/site-header.tsx`)

Enhanced with quick theme access:
- `ThemeToggleButton` positioned on the right side of the header
- Provides immediate theme switching without opening settings

### CSS Implementation (`src/app/globals.css`)

The application uses a sophisticated CSS custom property system for theming:

#### Color Variables

**Light Mode Variables:**
```css
:root {
  --background: oklch(1 0 0);           /* Pure white background */
  --foreground: oklch(0.145 0 0);       /* Nearly black text */
  --primary: oklch(0.205 0 0);          /* Dark primary color */
  --secondary: oklch(0.97 0 0);         /* Light gray secondary */
  /* ... additional colors */
}
```

**Dark Mode Variables:**
```css
.dark {
  --background: oklch(0.145 0 0);       /* Dark background */
  --foreground: oklch(0.985 0 0);       /* Light text */
  --primary: oklch(0.922 0 0);          /* Light primary color */
  --secondary: oklch(0.269 0 0);        /* Dark gray secondary */
  /* ... additional colors */
}
```

#### Theme Detection

The CSS uses the `@custom-variant dark (&:is(.dark *))` directive to automatically apply dark mode styles when the `.dark` class is present on a parent element.

#### Component-Specific Variables

Special attention has been given to component-specific theming:
- **Sidebar**: Custom variables for sidebar-specific colors
- **Charts**: Dedicated color schemes for data visualization
- **Interactive Elements**: Proper focus and hover states for both themes

## User Experience

### Settings Modal Access

Users can access theme controls through the settings modal:

1. Click the "Settings" button in the application sidebar
2. Navigate to the "Appearance" section
3. Select from three theme options:
   - **Light**: Always use light mode
   - **Dark**: Always use dark mode  
   - **System**: Follow system preference

### Quick Toggle

For rapid theme switching:

1. Use the theme toggle button in the application header (top-right)
2. Button shows current theme state with appropriate icon
3. Toggles between light and dark modes (bypasses system mode for simplicity)

### Visual Feedback

- **Icons**: Sun icon for light mode, moon icon for dark mode, desktop icon for system mode
- **Active States**: Selected theme option is highlighted in the settings
- **Smooth Transitions**: Theme changes are animated (can be disabled via provider config)

## Development Guidelines

### Adding New Components

When creating new components that need theme support:

1. Use Tailwind classes that reference CSS custom properties
2. Test in both light and dark modes
3. Ensure proper contrast ratios for accessibility
4. Use semantic color names (e.g., `bg-background`, `text-foreground`)

### Extending Theme Colors

To add new theme colors:

1. Add CSS custom properties to both `:root` and `.dark` selectors in `globals.css`
2. Map the properties in the `@theme inline` section
3. Update Tailwind configuration if needed
4. Test across all theme modes

### Performance Considerations

- Theme provider includes `disableTransitionOnChange` by default for better performance
- Components use proper client-side only rendering to prevent hydration issues
- Minimal JavaScript overhead with efficient theme state management

## Browser Support

The theme system supports all modern browsers:
- Chrome/Edge 88+
- Firefox 85+
- Safari 14+

## Accessibility

The theme implementation follows accessibility best practices:
- Proper color contrast ratios in both light and dark modes
- Keyboard navigation support for all theme controls
- Screen reader friendly labels and descriptions
- Respects user's system preference by default

## Troubleshooting

### Common Issues

**Hydration Warnings:**
- Ensure `suppressHydrationWarning` is set on the `<html>` element
- Use proper client-side only rendering for theme components

**Theme Not Persisting:**
- Check that cookies are enabled in the browser
- Verify theme provider is properly wrapped around the application

**Icons Not Showing:**
- Ensure `@tabler/icons-react` is properly installed
- Check import paths for theme-related icons

### Debug Mode

To debug theme issues:
1. Check browser dev tools for the presence of `.dark` class on the `<html>` element
2. Verify CSS custom properties are being applied correctly
3. Use the browser's local storage inspector to check theme persistence

## Advanced Component Theme Integration

### Third-Party Component Support

Several third-party components require special handling to support dark themes properly:

#### AG Grid Dark Theme

AG Grid v32+ uses the Theming API instead of CSS imports. Themes are imported as objects and configured programmatically:

```typescript
import { themeBalham, colorSchemeDark } from 'ag-grid-community';
```

Implementation uses the `useTheme` hook to dynamically switch between theme objects:

```typescript
import { useTheme } from 'next-themes';
import { themeBalham, colorSchemeDark } from 'ag-grid-community';

export function BioprocessGrid({ rowData }: BioprocessGridProps) {
  const { resolvedTheme } = useTheme();
  
  // Create light and dark theme objects
  const lightTheme = themeBalham;
  const darkTheme = themeBalham.withPart(colorSchemeDark);
  const themeClass = resolvedTheme === 'dark' ? darkTheme : lightTheme;
  
  return (
    <div style={{ height: 500, width: '100%' }}>
      <AgGridReact theme={themeClass} {...props} />
    </div>
  );
}
```

**Note**: AG Grid v32+ uses the modern Theming API where themes are JavaScript objects rather than CSS classes. This approach eliminates the need for CSS imports and provides better TypeScript support. The grid automatically handles CSS injection and provides features like theme composition using `.withPart()` method.

#### Plotly.js Dark Theme

Plotly charts require manual theme configuration through layout properties:

```typescript
import { useTheme } from 'next-themes';
import { Layout } from 'plotly.js';

export function BioprocessPlotlyChart({ data }: Props) {
  const { resolvedTheme } = useTheme();
  const isDark = resolvedTheme === 'dark';
  
  // Theme-specific color definitions
  const backgroundColor = isDark ? '#0a0a0a' : '#ffffff';
  const textColor = isDark ? '#e5e5e5' : '#171717';
  const gridColor = isDark ? '#262626' : '#e5e5e5';
  
  const layout: Partial<Layout> = {
    paper_bgcolor: backgroundColor,
    plot_bgcolor: backgroundColor,
    font: { color: textColor },
    yaxis: { 
      tickfont: { color: textColor },
      gridcolor: gridColor,
    },
    xaxis: { 
      tickfont: { color: textColor },
      gridcolor: gridColor,
    },
  };
  
  return <Plot data={data} layout={layout} />;
}
```

#### File Upload Component

Custom components should use Tailwind's theme-aware classes and CSS custom properties:

```typescript
// Instead of hardcoded colors
className="bg-white text-gray-700 border-gray-300"

// Use theme-aware classes
className="bg-card text-foreground border-muted-foreground/30"

// For complex conditional styling
className={`border-2 border-dashed rounded-md p-8 text-center cursor-pointer transition-colors
  ${isDragOver 
    ? 'border-primary bg-primary/10' 
    : 'border-muted-foreground/30 hover:border-muted-foreground/50 bg-background'
  }`}
```

### Component Theme Integration Guidelines

#### 1. Use the `useTheme` Hook

For components that need programmatic theme detection:

```typescript
import { useTheme } from 'next-themes';

export function MyComponent() {
  const { resolvedTheme } = useTheme();
  
  // Use resolvedTheme instead of theme to get the actual resolved value
  // (accounts for system preference when theme is set to "system")
  const isDark = resolvedTheme === 'dark';
  
  // Apply theme-specific logic
}
```

#### 2. Handle Client-Side Rendering

Theme-dependent components must handle hydration properly:

```typescript
import { useTheme } from 'next-themes';
import { useEffect, useState } from 'react';

export function ThemeAwareComponent() {
  const { resolvedTheme } = useTheme();
  const [mounted, setMounted] = useState(false);

  useEffect(() => {
    setMounted(true);
  }, []);

  if (!mounted) {
    // Return a neutral state or loading indicator
    return <div>Loading...</div>;
  }

  // Now safe to use theme-dependent rendering
}
```

#### 3. CSS Custom Properties vs Hardcoded Colors

**Recommended approach - CSS Custom Properties:**
```css
/* Use semantic color names that automatically adapt */
.my-component {
  background-color: var(--background);
  color: var(--foreground);
  border-color: var(--border);
}
```

**Avoid hardcoded colors:**
```css
/* This won't adapt to theme changes */
.my-component {
  background-color: #ffffff;
  color: #000000;
  border-color: #e5e5e5;
}
```

#### 4. Third-Party Library Integration Patterns

**Theme Objects (AG Grid v32+ pattern):**
```typescript
import { themeBalham, colorSchemeDark } from 'ag-grid-community';

const lightTheme = themeBalham;
const darkTheme = themeBalham.withPart(colorSchemeDark);
const selectedTheme = resolvedTheme === 'dark' ? darkTheme : lightTheme;
return <AgGridReact theme={selectedTheme} />;
```

**Configuration Objects (Plotly pattern):**
```typescript
const config = {
  backgroundColor: isDark ? '#1a1a1a' : '#ffffff',
  textColor: isDark ? '#ffffff' : '#000000',
};
return <LibraryComponent config={config} />;
```

**CSS Variables Override:**
```typescript
const style = {
  '--library-bg': isDark ? '#1a1a1a' : '#ffffff',
  '--library-text': isDark ? '#ffffff' : '#000000',
} as React.CSSProperties;
return <div style={style}><LibraryComponent /></div>;
```

### Testing Dark Mode Components

When implementing dark mode support:

1. **Test both themes**: Always verify components work in both light and dark modes
2. **Check contrast ratios**: Ensure sufficient color contrast for accessibility
3. **Verify state persistence**: Theme selection should persist across page reloads
4. **Test system preference**: Verify "system" theme option follows OS settings
5. **Mobile testing**: Test theme switching on mobile devices
6. **Animation performance**: Ensure theme transitions don't cause performance issues

### Common Pitfalls

1. **Using `theme` instead of `resolvedTheme`**: Always use `resolvedTheme` for actual theme detection
2. **Forgetting client-side rendering**: Theme-dependent components need hydration handling
3. **Hardcoding colors**: Use CSS custom properties instead of fixed color values
4. **Missing focus states**: Ensure interactive elements have proper focus styling in both themes
5. **Inconsistent spacing**: Some third-party components may need custom spacing adjustments per theme

## Future Enhancements

Potential improvements for the theme system:

- **Additional Themes**: Support for custom color themes beyond light/dark
- **Per-Component Themes**: Fine-grained theme control for individual UI sections
- **Theme Animations**: More sophisticated transition effects between themes
- **Theme Scheduling**: Automatic theme switching based on time of day
- **Accessibility Themes**: High contrast modes for users with visual impairments
- **Component Theme Registry**: Automatic registration system for theme-aware components

## Conclusion

The fermPlot theme implementation provides a robust, user-friendly, and accessible way for users to customize their viewing experience. The system is built with modern web standards, follows best practices, and provides both comprehensive controls and quick access options for theme management. With proper implementation of third-party component theming, the entire application maintains visual consistency across all interface elements. 