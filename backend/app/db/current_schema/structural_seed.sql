INSERT INTO public.audit_chain_head (id, latest_audit_id, latest_hash) VALUES (1, NULL, NULL);

INSERT INTO public.workspaces (id, slug, name, status) VALUES ('00000000-0000-4000-8000-000000000099', 'legacy-quarantine', 'Legacy Quarantine', 'quarantined');

INSERT INTO public.roles (id, name, description) VALUES ('6da0341e-a3d1-4327-9f4d-2469943bfb29', 'admin', 'Full administrative access across the platform');
INSERT INTO public.roles (id, name, description) VALUES ('e40dbee1-b5f0-40d3-a895-9de790c0640e', 'scientist', 'Scientific analysis and data interpretation access');
INSERT INTO public.roles (id, name, description) VALUES ('24d3be17-b245-4677-95bb-21d8431c7101', 'technician', 'Operational data entry and run execution access');
INSERT INTO public.roles (id, name, description) VALUES ('fb6b16d6-50b2-4040-a508-96e2bfa9a61d', 'viewer', 'Read-only access to platform data');

INSERT INTO public.system_settings (key, value, description) VALUES ('default_timezone', '"UTC"', 'Default timezone for data imports without timezone info');

INSERT INTO public.units (id, symbol, name, unit_type, conversion_factor, base_unit_id, conversion_offset) VALUES ('1805ce6f-b507-4bbe-8ba0-1f4323c86cd4', '%', 'percent', 'dimensionless', NULL, NULL, NULL);
INSERT INTO public.units (id, symbol, name, unit_type, conversion_factor, base_unit_id, conversion_offset) VALUES ('b4b4173a-6ded-4d83-8fa1-6455d8bb2623', 'kg', 'kilogram', 'mass', NULL, NULL, NULL);
INSERT INTO public.units (id, symbol, name, unit_type, conversion_factor, base_unit_id, conversion_offset) VALUES ('17cfb286-cb3a-40de-a0b3-17bfad5a2077', 'mmol/L*hr', 'millimoles per liter per hour', 'rate_density', NULL, NULL, NULL);
INSERT INTO public.units (id, symbol, name, unit_type, conversion_factor, base_unit_id, conversion_offset) VALUES ('8250c22f-b83e-4604-a56c-0e7de76a4aa4', 'C', 'degree Celsius', 'temperature', NULL, NULL, NULL);
INSERT INTO public.units (id, symbol, name, unit_type, conversion_factor, base_unit_id, conversion_offset) VALUES ('28524364-574b-4faf-8590-967bcca79077', 'RPM', 'revolutions per minute', 'rotational_speed', NULL, NULL, NULL);
INSERT INTO public.units (id, symbol, name, unit_type, conversion_factor, base_unit_id, conversion_offset) VALUES ('6513dff2-3820-4fec-8140-b1db814900ca', 'L', 'liter', 'volume', NULL, NULL, NULL);
INSERT INTO public.units (id, symbol, name, unit_type, conversion_factor, base_unit_id, conversion_offset) VALUES ('54205f96-bdcb-4cf4-87b7-405f5e89d5f3', 'g/L', 'grams per liter', 'concentration', NULL, NULL, NULL);
INSERT INTO public.units (id, symbol, name, unit_type, conversion_factor, base_unit_id, conversion_offset) VALUES ('b87ff740-6aa4-4d28-ae08-962403e211a0', 'g/L/h', 'grams per liter per hour', 'productivity', NULL, NULL, NULL);
INSERT INTO public.units (id, symbol, name, unit_type, conversion_factor, base_unit_id, conversion_offset) VALUES ('7ee1e573-e912-4d47-a6e4-35f40a922a72', '1', 'dimensionless', 'dimensionless', NULL, NULL, NULL);
INSERT INTO public.units (id, symbol, name, unit_type, conversion_factor, base_unit_id, conversion_offset) VALUES ('9f98d235-344c-4926-af00-7b8be248a1da', 'mM', 'millimolar', 'concentration', NULL, NULL, NULL);
INSERT INTO public.units (id, symbol, name, unit_type, conversion_factor, base_unit_id, conversion_offset) VALUES ('2c91af90-0cfc-4599-84a4-72d0788be677', '10^6 cells/mL', 'million cells per milliliter', 'cell_density', NULL, NULL, NULL);
INSERT INTO public.units (id, symbol, name, unit_type, conversion_factor, base_unit_id, conversion_offset) VALUES ('03920f13-960b-4679-a71b-84d406118d33', '10^6 cell day/mL', 'million cell-days per milliliter', 'integrated_cell_density', NULL, NULL, NULL);
INSERT INTO public.units (id, symbol, name, unit_type, conversion_factor, base_unit_id, conversion_offset) VALUES ('5b8bfa6f-19dd-4195-a6f9-dbd05526c5ab', 'pg/cell/day', 'picograms per cell per day', 'specific_productivity', NULL, NULL, NULL);
INSERT INTO public.units (id, symbol, name, unit_type, conversion_factor, base_unit_id, conversion_offset) VALUES ('d3b1a33d-71d6-4294-a7d6-88d91c746380', 'mOsm/kg', 'milliosmoles per kilogram', 'osmolality', NULL, NULL, NULL);
INSERT INTO public.units (id, symbol, name, unit_type, conversion_factor, base_unit_id, conversion_offset) VALUES ('39da4b64-c6cd-45a1-bd99-019715190eec', 'cP', 'centipoise', 'viscosity', NULL, NULL, NULL);
INSERT INTO public.units (id, symbol, name, unit_type, conversion_factor, base_unit_id, conversion_offset) VALUES ('76cbe879-ed69-43a0-b8f0-18ec8743d9dd', 'um', 'micrometer', 'length', NULL, NULL, NULL);
INSERT INTO public.units (id, symbol, name, unit_type, conversion_factor, base_unit_id, conversion_offset) VALUES ('b6ff311f-bc67-445c-9132-6f2295babe99', 'AU/mL', 'arbitrary units per milliliter', 'activity_concentration', NULL, NULL, NULL);
