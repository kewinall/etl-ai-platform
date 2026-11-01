import java.io.BufferedReader;
import java.io.InputStreamReader;
import java.sql.Connection;
import java.sql.DriverManager;
import java.sql.PreparedStatement;
import java.sql.ResultSet;
import java.util.Properties;
import java.util.UUID;

/** Separate read-only final/ledger observation; never accepts writer status as proof. */
class P4DecimalFinalVerifier {
    private static void require(boolean condition) {
        if (!condition) throw new IllegalStateException("P4 final/ledger oracle mismatch");
    }

    public static void main(String[] args) throws Exception {
        require(args.length == 2);
        String run = args[0], scope = args[1];
        require(UUID.fromString(run).toString().equals(run));
        require(scope.matches("[0-9a-f]{64}"));
        String password = new BufferedReader(new InputStreamReader(System.in)).readLine();
        require(password != null && !password.isEmpty() && password.length() <= 128);
        Class.forName("com.vertica.jdbc.Driver");
        Properties properties = new Properties();
        properties.setProperty("user", "etl_ai_trial_verifier");
        properties.setProperty("password", password);
        properties.setProperty("TLSmode", "disable");
        properties.setProperty("ConnectionLoadBalance", "0");
        properties.setProperty("Label", "WS0059_P4_DECIMAL_FINAL_VERIFY");
        try (Connection connection = DriverManager.getConnection(
                "jdbc:vertica://vertica-lab:5433/AIServer", properties)) {
            connection.setReadOnly(true);
            int ledgerCount = 0, finalCount = 0;
            try (PreparedStatement ledger = connection.prepareStatement(
                    "SELECT batch_key,scope_key,run_id,row_count " +
                    "FROM etl_ai_p4_runtime.batch_ledger " +
                    "WHERE batch_key=? OR scope_key=?")) {
                ledger.setQueryTimeout(20);
                ledger.setString(1, run);
                ledger.setString(2, scope);
                try (ResultSet rows = ledger.executeQuery()) {
                    while (rows.next()) {
                        ledgerCount++;
                        require(ledgerCount == 1 && run.equals(rows.getString(1))
                                && scope.equals(rows.getString(2))
                                && run.equals(rows.getString(3))
                                && rows.getInt(4) == 5);
                    }
                }
            }
            try (PreparedStatement target = connection.prepareStatement(
                    "SELECT row_id,group_id,amount,quantity,_etl_batch_key,_etl_run_id,_etl_row_seq " +
                    "FROM etl_ai_p4_decimal.raw_rows WHERE _etl_batch_key=? " +
                    "ORDER BY _etl_row_seq")) {
                target.setQueryTimeout(20);
                target.setString(1, run);
                try (ResultSet rows = target.executeQuery()) {
                    while (rows.next()) {
                        finalCount++;
                        require(finalCount <= 5);
                        int i = finalCount - 1;
                        String[] groups = {"G1", "G1", "G2", "G2", null};
                        String[] amounts = {"10.25", null, "0.00", "-3.50", "100.00"};
                        long[] quantities = {2, 1, 0, 3, 1};
                        java.math.BigDecimal amount = rows.getBigDecimal(3);
                        long quantity = rows.getLong(4);
                        require(!rows.wasNull()
                                && ("A" + finalCount).equals(rows.getString(1))
                                && java.util.Objects.equals(groups[i], rows.getString(2))
                                && (amounts[i] == null ? amount == null : amount != null
                                    && amount.compareTo(new java.math.BigDecimal(amounts[i])) == 0
                                    && amount.scale() == 2)
                                && quantity == quantities[i]
                                && run.equals(rows.getString(5))
                                && run.equals(rows.getString(6))
                                && rows.getInt(7) == finalCount);
                    }
                }
            }
            require((ledgerCount == 1 && finalCount == 5)
                    || (ledgerCount == 0 && finalCount == 0));
            if (ledgerCount == 1) {
                System.out.println("{\"status\":\"VERIFIED_COMMITTED\",\"final_rows\":5," +
                        "\"ledger_rows\":1,\"read_only\":true}");
            } else {
                System.out.println("{\"status\":\"VERIFIED_ABSENT\",\"final_rows\":0," +
                        "\"ledger_rows\":0,\"read_only\":true}");
            }
        }
    }
}
