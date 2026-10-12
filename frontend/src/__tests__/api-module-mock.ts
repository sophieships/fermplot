export type ApiModuleMock<Module> = {
  [Export in keyof Module]?: Module[Export] extends (...args: never[]) => unknown
    ? Module[Export]
    : Partial<Module[Export]>;
};
