'use client';

import * as ToggleGroupPrimitive from '@radix-ui/react-toggle-group';
import { cva, type VariantProps } from 'class-variance-authority';
import * as React from 'react';
import { toggleVariants } from '@/components/ui/toggle';
import { cn } from '@/lib/utils';

const toggleGroupVariants = cva(
  'group/toggle-group flex w-fit items-center rounded-md data-[variant=outline]:shadow-xs',
  {
    variants: {
      variant: {
        default: '',
        outline: '',
        segmented: 'gap-0.5 border bg-card p-0.5',
      },
    },
  }
);

const toggleGroupItemVariants = cva(
  'min-w-0 flex-1 shrink-0 rounded-none shadow-none first:rounded-l-md last:rounded-r-md focus:z-10 focus-visible:z-10 data-[variant=outline]:border-l-0 data-[variant=outline]:first:border-l',
  {
    variants: {
      variant: {
        default: '',
        outline: '',
        segmented:
          'h-6 flex-none gap-1.25 rounded-sm px-2 text-xs text-muted-foreground first:rounded-l-sm last:rounded-r-sm hover:text-foreground',
      },
      layout: {
        stacked: 'flex-col gap-1 p-3',
      },
    },
  }
);

const ToggleGroupContext = React.createContext<VariantProps<typeof toggleVariants>>({
  size: 'default',
  variant: 'default',
});

function ToggleGroup({
  className,
  variant,
  size,
  children,
  ...props
}: React.ComponentProps<typeof ToggleGroupPrimitive.Root> & VariantProps<typeof toggleVariants>) {
  return (
    <ToggleGroupPrimitive.Root
      data-slot="toggle-group"
      data-variant={variant}
      data-size={size}
      className={cn(toggleGroupVariants({ variant }), className)}
      {...props}
    >
      <ToggleGroupContext.Provider value={{ variant, size }}>
        {children}
      </ToggleGroupContext.Provider>
    </ToggleGroupPrimitive.Root>
  );
}

function ToggleGroupItem({
  className,
  children,
  variant,
  size,
  layout,
  ...props
}: React.ComponentProps<typeof ToggleGroupPrimitive.Item> &
  VariantProps<typeof toggleVariants> &
  Pick<VariantProps<typeof toggleGroupItemVariants>, 'layout'>) {
  const context = React.useContext(ToggleGroupContext);
  const itemVariant = context.variant || variant;

  return (
    <ToggleGroupPrimitive.Item
      data-slot="toggle-group-item"
      data-variant={itemVariant}
      data-size={context.size || size}
      className={cn(
        toggleVariants({
          variant: itemVariant,
          size: context.size || size,
        }),
        toggleGroupItemVariants({ variant: itemVariant, layout }),
        className
      )}
      {...props}
    >
      {children}
    </ToggleGroupPrimitive.Item>
  );
}

export { ToggleGroup, ToggleGroupItem };
