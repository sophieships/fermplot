# SES recipient TLS

The app sends mail through the configured SES configuration set. Its Terraform
resource adopts the existing set and requires TLS for the connection from SES
to the recipient's mail server. SES drops mail if it cannot establish TLS.

## Rollout

Set `SES_REGION` and `SES_CONFIGURATION_SET` to the Terraform inputs for
this deployment before running the commands. The import ID is the value of
`ses_configuration_set`. Terraform uses the `ses_region` provider for the import.

1. Import the existing set into the alpha Terraform state with the usual
   deployment inputs.

   ```bash
   terraform import aws_sesv2_configuration_set.app_mail "$SES_CONFIGURATION_SET"
   ```

2. Plan the configuration-set update.
3. Verify that the plan changes `delivery_options.tls_policy` to `REQUIRE` in place.
4. Resolve any other configuration-set changes before applying the plan.
5. Apply the reviewed plan.
6. Query the configuration set.

   ```bash
   aws sesv2 get-configuration-set \
     --region "$SES_REGION" --configuration-set-name "$SES_CONFIGURATION_SET" \
     --query 'DeliveryOptions.TlsPolicy' --output text
   ```

7. Verify that the output is `REQUIRE`.
8. Verify delivery of an invite to a controlled mailbox.
9. Verify delivery of a password reset to the same mailbox.
10. Confirm that bounce notifications still reach the operator.

An API response accepting the request doesn't confirm email delivery.

If a recipient's server cannot use TLS, use an address with TLS support or
deliver the invite through the existing secure manual process.
