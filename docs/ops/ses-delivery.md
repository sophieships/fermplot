# SES recipient TLS

The app sends mail through the configured SES configuration set. Its Terraform
resource adopts the existing set and requires TLS for the connection from SES
to the recipient's mail server. SES drops mail if it cannot establish TLS.

## Rollout

Set `SES_REGION` and `SES_CONFIGURATION_SET` to the Terraform inputs for
this deployment before running the commands.

1. Import the existing set into the alpha Terraform state with the usual
   deployment inputs. The import ID is the value of `ses_configuration_set`,
   and Terraform uses the `ses_region` provider for the import.

   ```bash
   terraform import aws_sesv2_configuration_set.app_mail "$SES_CONFIGURATION_SET"
   ```

   Plan and verify an in-place update of `delivery_options.tls_policy` to
   `REQUIRE`. Resolve any other configuration-set changes before applying.
2. After applying the reviewed plan, query the configuration set and verify
   the output is `REQUIRE`.

   ```bash
   aws sesv2 get-configuration-set \
     --region "$SES_REGION" --configuration-set-name "$SES_CONFIGURATION_SET" \
     --query 'DeliveryOptions.TlsPolicy' --output text
   ```

3. Verify an invite and password reset arrive at a controlled mailbox, and
   confirm bounce notifications still reach the operator. An API response
   accepting the request doesn't confirm email delivery.

If a recipient's server cannot use TLS, use an address with TLS support or
deliver the invite through the existing secure manual process.
