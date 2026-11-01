import java.io.BufferedReader;
import java.io.InputStreamReader;
import java.sql.Connection;
import java.sql.DriverManager;
import java.sql.PreparedStatement;
import java.sql.ResultSet;
import java.util.Properties;
import java.util.UUID;

/** Separate read-only final/ledger observation; never accepts writer status as proof. */
class P4CustomerFinalVerifier {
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
        properties.setProperty("Label", "WS0059_P4_CUSTOMER_FINAL_VERIFY");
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
                                && rows.getInt(4) == 2);
                    }
                }
            }
            try (PreparedStatement target = connection.prepareStatement(
                    "SELECT region,n_customers,_etl_batch_key,_etl_run_id,_etl_row_seq " +
                    "FROM etl_ai_p4_customer.region_counts WHERE _etl_batch_key=? " +
                    "ORDER BY _etl_row_seq")) {
                target.setQueryTimeout(20);
                target.setString(1, run);
                try (ResultSet rows = target.executeQuery()) {
                    while (rows.next()) {
                        finalCount++;
                        long count = rows.getLong(2);
                        require(finalCount <= 2
                                && (finalCount == 1 ? "北區" : "南區").equals(rows.getString(1))
                                && !rows.wasNull() && count == finalCount
                                && run.equals(rows.getString(3))
                                && run.equals(rows.getString(4))
                                && rows.getInt(5) == finalCount);
                    }
                }
            }
            require((ledgerCount == 1 && finalCount == 2)
                    || (ledgerCount == 0 && finalCount == 0));
            if (ledgerCount == 1) {
                System.out.println("{\"status\":\"VERIFIED_COMMITTED\",\"final_rows\":2," +
                        "\"ledger_rows\":1,\"read_only\":true}");
            } else {
                System.out.println("{\"status\":\"VERIFIED_ABSENT\",\"final_rows\":0," +
                        "\"ledger_rows\":0,\"read_only\":true}");
            }
        }
    }
}
